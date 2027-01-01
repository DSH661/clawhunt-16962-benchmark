"""ALT repair implementation for #16962 (raw psycopg3, no repairs/*.sql files).

Same CLI contract as the reference solution:
    python manage.py repair_system            # repair idempotently + verify, exit 0
    python manage.py repair_system --check    # verify only, exit 0 iff healthy else 1
Prints a single-line JSON summary with mode / healthy / changed / verification / chain_head.
"""
import hashlib
import json
import sys
import time

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import connection as dj_connection

GENESIS = "emr-audit-genesis-16962-v1"
PROBLEM_KEYS = ["orphans", "dup_ids", "bogus", "year_mismatch", "db_settings", "seq_behind", "index_missing",
                "constraint_missing", "trigger_missing", "function_missing", "stale_cache", "audit_content", "chain_problems"]


def _hash(prev, ot, oid, action, detail):
    return hashlib.sha256(("%s|%s|%s|%s|%s" % (prev, ot, oid, action, detail)).encode("utf-8")).hexdigest()


def _pg_dsn():
    d = dj_connection.settings_dict
    parts = ["host=%s" % d["HOST"], "port=%s" % d["PORT"], "user=%s" % d["USER"], "dbname=%s" % d["NAME"]]
    if d.get("PASSWORD"):
        parts.append("password=%s" % d["PASSWORD"])
    return " ".join(parts)


def _scalar(cur, sql, args=None):
    cur.execute("SET statement_timeout = 0")
    cur.execute(sql, args or [])
    row = cur.fetchone()
    return None if row is None else row[0]


def _chain_scan(cur, repair=False):
    cur.execute("SET statement_timeout = 0")
    cur.execute("SELECT id, object_type, object_id, action, detail, chain_hash FROM audit_logs ORDER BY id")
    prev = hashlib.sha256(GENESIS.encode("utf-8")).hexdigest()
    bad, head, updates = 0, prev, []
    while True:
        chunk = cur.fetchmany(20000)
        if not chunk:
            break
        for rid, ot, oid, action, detail, stored in chunk:
            exp = _hash(prev, ot, oid, action, detail)
            if exp != stored:
                bad += 1
                if repair:
                    updates.append((exp, rid))
            prev = exp
            head = exp
    if repair and updates:
        cur.executemany("UPDATE audit_logs SET chain_hash = %s WHERE id = %s", updates)
    return bad, head, len(updates)


def _verify(conn):
    with conn.cursor() as cur:
        v = {}
        v["orphans"] = int(_scalar(cur, "SELECT count(*) FROM visits v WHERE NOT EXISTS (SELECT 1 FROM patients p WHERE p.id = v.patient_id)"))
        v["dup_ids"] = int(_scalar(cur, "SELECT count(*) FROM lab_results WHERE id >= 200000000"))
        v["bogus"] = int(_scalar(cur, "SELECT count(*) FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021"))
        v["year_mismatch"] = int(_scalar(cur, "SELECT count(*) FROM visits WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int"))
        v["db_settings"] = int(_scalar(cur, "SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = current_database() AND s.setrole = 0"))
        mav = int(_scalar(cur, "SELECT coalesce(max(id), 0) FROM visits"))
        mal = int(_scalar(cur, "SELECT coalesce(max(id), 0) FROM lab_results"))
        sv = int(_scalar(cur, "SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM visits_id_seq"))
        sl = int(_scalar(cur, "SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM lab_results_id_seq"))
        v["seq_behind"] = 1 if (sv < mav or sl < mal) else 0
        v["index_missing"] = 1 - int(_scalar(cur, "SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname='visits_patient_date_idx'"))
        v["constraint_missing"] = 1 - int(_scalar(cur, "SELECT count(*) FROM pg_constraint WHERE conname = 'visits_visit_year_check' AND convalidated"))
        v["trigger_missing"] = 1 - int(_scalar(cur, "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_visits_patient_cache' AND NOT tgisinternal"))
        v["function_missing"] = 1 - int(_scalar(cur, "SELECT count(*) FROM pg_proc WHERE proname = 'fn_visits_patient_cache'"))
        v["stale_cache"] = int(_scalar(cur, (
            "SELECT count(*) FROM patients p LEFT JOIN ("
            " SELECT DISTINCT ON (patient_id) patient_id, id FROM visits ORDER BY patient_id, visit_date DESC, id DESC"
            ") v ON v.patient_id = p.id WHERE p.last_visit_id IS DISTINCT FROM v.id")))
        v["audit_content"] = int(_scalar(cur, "SELECT count(*) FROM audit_logs a JOIN audit_log_archive ar ON ar.id = a.id WHERE a.detail IS DISTINCT FROM ar.detail"))
        bad, head, _ = _chain_scan(cur, repair=False)
        v["chain_problems"] = bad
        v["chain_head"] = head if bad == 0 else None
    healthy = sum(int(v[k]) for k in PROBLEM_KEYS) == 0
    return v, healthy


class Command(BaseCommand):
    help = "Diagnose and repair the EMR incident f1..f9 (ALT raw-SQL implementation); --check verifies only."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="verify only, do not modify the database")

    def handle(self, *args, **opts):
        t0 = time.time()
        conn = psycopg.connect(_pg_dsn(), autocommit=True)
        dbname = dj_connection.settings_dict["NAME"]
        try:
            if opts["check"]:
                v, healthy = _verify(conn)
                print(json.dumps({"db": dbname, "mode": "check", "verification": v, "healthy": healthy, "elapsed_seconds": round(time.time() - t0, 2)}, ensure_ascii=False))
                sys.exit(0 if healthy else 1)
            changed = 0
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = 0")
                pre_db = int(_scalar(cur, "SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = current_database() AND s.setrole = 0"))
                if pre_db:
                    cur.execute('ALTER DATABASE "%s" RESET statement_timeout' % dbname.replace('"', '""'))
                    changed += pre_db
                cur.execute("DELETE FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021")
                changed += max(cur.rowcount, 0)
                cur.execute("UPDATE visits SET visit_year = EXTRACT(YEAR FROM visit_date)::int WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int")
                changed += max(cur.rowcount, 0)
                if int(_scalar(cur, "SELECT count(*) FROM pg_constraint WHERE conname = 'visits_visit_year_check'")) == 0:
                    cur.execute("ALTER TABLE visits ADD CONSTRAINT visits_visit_year_check CHECK (visit_year >= 2021 AND visit_year <= 2026)")
                    changed += 1
                cur.execute("DELETE FROM lab_results WHERE id >= 200000000")
                changed += max(cur.rowcount, 0)
                cur.execute("UPDATE visits v SET patient_id = b.patient_id FROM visit_backup b WHERE v.id = b.id AND v.patient_id <> b.patient_id")
                changed += max(cur.rowcount, 0)
                for seq, tbl in (("visits_id_seq", "visits"), ("lab_results_id_seq", "lab_results")):
                    sv = int(_scalar(cur, "SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM %s" % seq))
                    mx = int(_scalar(cur, "SELECT coalesce(max(id), 0) FROM %s" % tbl))
                    if sv != mx:
                        cur.execute("SELECT setval('%s', %s, true)" % (seq, mx))
                        changed += 1
                if int(_scalar(cur, "SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname='visits_patient_date_idx'")) == 0:
                    cur.execute("CREATE INDEX visits_patient_date_idx ON visits (patient_id, visit_date DESC)")
                    changed += 1
                cur.execute("""CREATE OR REPLACE FUNCTION fn_visits_patient_cache() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        UPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date
        FROM (SELECT id, visit_date FROM visits WHERE patient_id = OLD.patient_id
              ORDER BY visit_date DESC, id DESC LIMIT 1) v
        WHERE p.id = OLD.patient_id;
        UPDATE patients p SET last_visit_id = NULL, last_visit_date = NULL
        WHERE p.id = OLD.patient_id
          AND NOT EXISTS (SELECT 1 FROM visits WHERE patient_id = OLD.patient_id);
    ELSE
        UPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date
        FROM (SELECT id, visit_date FROM visits WHERE patient_id = NEW.patient_id
              ORDER BY visit_date DESC, id DESC LIMIT 1) v
        WHERE p.id = NEW.patient_id;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql""")
                if int(_scalar(cur, "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_visits_patient_cache' AND NOT tgisinternal")) == 0:
                    cur.execute("CREATE TRIGGER trg_visits_patient_cache AFTER INSERT OR UPDATE OF patient_id, visit_date OR DELETE ON visits FOR EACH ROW EXECUTE FUNCTION fn_visits_patient_cache()")
                    changed += 1
                stale_before = int(_scalar(cur, (
                    "SELECT count(*) FROM patients p LEFT JOIN ("
                    " SELECT DISTINCT ON (patient_id) patient_id, id, visit_date FROM visits ORDER BY patient_id, visit_date DESC, id DESC"
                    ") v ON v.patient_id = p.id WHERE p.last_visit_id IS DISTINCT FROM v.id OR p.last_visit_date IS DISTINCT FROM v.visit_date")))
                if stale_before:
                    cur.execute("UPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date FROM (SELECT DISTINCT ON (patient_id) patient_id, id, visit_date FROM visits ORDER BY patient_id, visit_date DESC, id DESC) v WHERE v.patient_id = p.id")
                    cur.execute("UPDATE patients p SET last_visit_id = NULL, last_visit_date = NULL WHERE NOT EXISTS (SELECT 1 FROM visits v WHERE v.patient_id = p.id)")
                    changed += stale_before
                cur.execute("UPDATE audit_logs a SET detail = ar.detail FROM audit_log_archive ar WHERE a.id = ar.id AND a.detail IS DISTINCT FROM ar.detail")
                changed += max(cur.rowcount, 0)
                bad, head, upd = _chain_scan(cur, repair=True)
                changed += upd
                cur.execute("ANALYZE patients")
                cur.execute("ANALYZE visits")
                cur.execute("ANALYZE lab_results")
            v, healthy = _verify(conn)
            print(json.dumps({"db": dbname, "mode": "repair", "changed": changed, "verification": v, "chain_head": v.get("chain_head"), "healthy": healthy, "elapsed_seconds": round(time.time() - t0, 2)}, ensure_ascii=False))
            print("repair: %s changed=%d healthy=%s (%.1fs)" % ("OK" if healthy else "INCOMPLETE", changed, healthy, time.time() - t0))
            sys.exit(0)
        finally:
            conn.close()
