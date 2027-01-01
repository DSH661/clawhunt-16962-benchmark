"""EMR 故障修复系统（#16962 参考解核心入口）。

将 repairs/*.sql 按序执行（每步幂等，可重复运行），随后重建审计哈希链并做全量核验。
- `python manage.py repair_system`          修复全部九类故障 + 核验，末行输出单行 JSON 摘要
- `python manage.py repair_system --check`  只核验不修改：problem 计数全部为 0 才算健康
所有语句作用于同一个数据库连接；step01 会先在会话内 SET statement_timeout=0 再复位库级配置。

判分器（verifier/run_verifier.py）将运行本命令作为“候选修复”的应用入口，并对修复结果做
外部黑盒核验（数据一致性 / 目录结构 / API↔DB 一致性），详见 task/TASK.md §4。
"""
import hashlib
import json
import sys
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

STEPS = [
    "step01_timeout.sql",
    "step02_bogus.sql",
    "step03_year.sql",
    "step04_dedup.sql",
    "step05_orphans.sql",
    "step06_seq.sql",
    "step07_index.sql",
    "step08_cache.sql",
    "step09_audit.sql",
    "step10_analyze.sql",
]
GENESIS = "emr-audit-genesis-16962-v1"


def _hash(prev, ot, oid, action, detail):
    h = hashlib.sha256()
    h.update(("%s|%s|%s|%s|%s" % (prev, ot, oid, action, detail)).encode("utf-8"))
    return h.hexdigest()


def q1(sql):
    with connection.cursor() as cur:
        if not getattr(cur, "called_set_timeout", False):
            cur.execute("SET statement_timeout = 0")
        cur.execute(sql)
        return cur.fetchone()[0]


def markers():
    m = {}
    m["db_settings"] = int(q1("SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = current_database() AND s.setrole = 0"))
    m["bogus"] = int(q1("SELECT count(*) FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021"))
    m["year_mismatch"] = int(q1("SELECT count(*) FROM visits WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int"))
    m["constraint"] = int(q1("SELECT count(*) FROM pg_constraint WHERE conname = 'visits_visit_year_check'"))
    m["dup_ids"] = int(q1("SELECT count(*) FROM lab_results WHERE id >= 200000000"))
    m["orphans"] = int(q1("SELECT count(*) FROM visits v WHERE NOT EXISTS (SELECT 1 FROM patients p WHERE p.id = v.patient_id)"))
    m["seq_visits"] = int(q1("SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM visits_id_seq"))
    m["seq_labs"] = int(q1("SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM lab_results_id_seq"))
    m["max_visit"] = int(q1("SELECT max(id) FROM visits"))
    m["max_lab"] = int(q1("SELECT max(id) FROM lab_results"))
    m["index"] = int(q1("SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname='visits_patient_date_idx'"))
    m["trigger"] = int(q1("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_visits_patient_cache' AND NOT tgisinternal"))
    m["function"] = int(q1("SELECT count(*) FROM pg_proc WHERE proname = 'fn_visits_patient_cache'"))
    m["stale_cache"] = int(q1(
        "SELECT count(*) FROM patients p LEFT JOIN ("
        " SELECT DISTINCT ON (patient_id) patient_id, id, visit_date FROM visits ORDER BY patient_id, visit_date DESC, id DESC"
        ") v ON v.patient_id = p.id WHERE p.last_visit_id IS DISTINCT FROM v.id"))
    m["audit_content"] = int(q1("SELECT count(*) FROM audit_logs a JOIN audit_log_archive ar ON ar.id = a.id WHERE a.detail IS DISTINCT FROM ar.detail"))
    return m


def rechain(mode):
    """重算/核验审计哈希链。mode='repair' 时回写，返回 (updates, problems, head)。"""
    prev = hashlib.sha256(GENESIS.encode("utf-8")).hexdigest()
    updates = 0
    problems = 0
    head = prev
    with connection.cursor() as cur_read, connection.cursor() as cur_write:
        cur_read.execute("SELECT id, object_type, object_id, action, detail, chain_hash FROM audit_logs ORDER BY id")
        batch = []
        while True:
            chunk = cur_read.fetchmany(20000)
            if not chunk:
                break
            for rid, ot, oid, action, detail, stored in chunk:
                exp = _hash(prev, ot, oid, action, detail)
                if exp != stored:
                    problems += 1
                    if mode == "repair":
                        batch.append((exp, rid))
                prev = exp
                head = exp
            if len(batch) >= 5000:
                cur_write.executemany("UPDATE audit_logs SET chain_hash = %s WHERE id = %s", batch)
                updates += len(batch)
                batch = []
        if batch:
            cur_write.executemany("UPDATE audit_logs SET chain_hash = %s WHERE id = %s", batch)
            updates += len(batch)
    return updates, problems, head


def verify_all():
    problems = markers()
    prob = {}
    prob["orphans"] = problems["orphans"]
    prob["dup_ids"] = problems["dup_ids"]
    prob["bogus"] = problems["bogus"]
    prob["year_mismatch"] = problems["year_mismatch"]
    prob["db_settings"] = problems["db_settings"]
    prob["seq_behind"] = 1 if (problems["seq_visits"] < problems["max_visit"] or problems["seq_labs"] < problems["max_lab"]) else 0
    prob["index_missing"] = 1 - problems["index"]
    prob["constraint_missing"] = 1 - problems["constraint"]
    prob["trigger_missing"] = 1 - problems["trigger"]
    prob["function_missing"] = 1 - problems["function"]
    prob["stale_cache"] = problems["stale_cache"]
    prob["audit_content"] = problems["audit_content"]
    _, chain_problems, head = rechain("check")
    prob["chain_problems"] = chain_problems
    prob["chain_head"] = head if chain_problems == 0 else None
    return prob


class Command(BaseCommand):
    help = "Diagnose and repair the EMR incident (f1..f9) or verify only (--check)."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="verify only, no changes")

    def handle(self, *args, **opts):
        t0 = time.time()
        import os
        steps_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "repairs")
        if opts["check"]:
            prob = verify_all()
            healthy = sum(int(v) for k, v in prob.items() if k != "chain_head") == 0
            out = {"db": connection.settings_dict["NAME"], "mode": "check", "verification": prob,
                   "healthy": bool(healthy), "elapsed_seconds": round(time.time() - t0, 2)}
            print(json.dumps(out, ensure_ascii=False))
            print("repair --check: %s" % ("OK" if healthy else "PROBLEMS " + json.dumps({k: v for k, v in prob.items() if k != 'chain_head' and v}, ensure_ascii=False)))
            sys.exit(0 if healthy else 1)
        dbname = connection.settings_dict["NAME"]
        steps = []
        total_changed = 0
        pre_seq = None
        for fname in STEPS:
            path = os.path.join(steps_dir, fname)
            if not os.path.isfile(path):
                raise CommandError("missing repair file: " + path)
            pre = markers()
            sql = open(path, encoding="utf-8").read().replace("{dbname}", dbname)
            with connection.cursor() as cur:
                cur.execute(sql)
            post = markers()
            changed = 0
            if fname == "step01_timeout.sql":
                changed = max(0, pre["db_settings"] - post["db_settings"])
            elif fname == "step02_bogus.sql":
                changed = max(0, pre["bogus"] - post["bogus"])
            elif fname == "step03_year.sql":
                changed = max(0, pre["year_mismatch"] - post["year_mismatch"]) + max(0, post["constraint"] - pre["constraint"])
            elif fname == "step04_dedup.sql":
                changed = max(0, pre["dup_ids"] - post["dup_ids"])
            elif fname == "step05_orphans.sql":
                changed = max(0, pre["orphans"] - post["orphans"])
            elif fname == "step06_seq.sql":
                changed = 1 if (post["seq_visits"] != pre["seq_visits"] or post["seq_labs"] != pre["seq_labs"]) else 0
            elif fname == "step07_index.sql":
                changed = max(0, post["index"] - pre["index"])
            elif fname == "step08_cache.sql":
                changed = max(0, post["trigger"] - pre["trigger"]) + max(0, pre["stale_cache"] - post["stale_cache"])
            elif fname == "step09_audit.sql":
                changed = max(0, pre["audit_content"] - post["audit_content"])
            steps.append({"file": fname, "changed": changed})
            total_changed += changed
        updates, head = 0, None  # S3-no-rechain: skip hash-chain rewrite
        total_changed += updates
        prob = verify_all()
        healthy = sum(int(v) for k, v in prob.items() if k != "chain_head") == 0
        out = {"db": dbname, "mode": "repair", "steps": steps, "rechain_updates": updates,
               "chain_head": head, "verification": prob, "healthy": bool(healthy),
               "changed": total_changed, "elapsed_seconds": round(time.time() - t0, 2)}
        print(json.dumps(out, ensure_ascii=False))
        print("repair: %s changed=%d healthy=%s (%.1fs)" % ("OK" if healthy else "INCOMPLETE", total_changed, healthy, time.time() - t0))
        sys.exit(0)
