#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent verifier for #16962 《EMR 医疗故障诊断与恢复》 (40 checks in 5 groups).

Usage:
    python verifier/run_verifier.py --target solution/reference --out verifier/report.json
    python verifier/run_verifier.py --target task/initial       --out verifier/starter-report.json
Env:
    EMR_DB_HOST (127.0.0.1) EMR_DB_PORT (54329) EMR_DB_USER (postgres) EMR_DB_PASSWORD ('')
    EMR_VERIFY_SCALE = full (default: 100k patients / 1M visits / 1.5M labs) | small (2k/20k/30k)

The verifier never imports target code. It copies the target workspace to a temp dir, creates a
throw-away PostgreSQL database, runs the target's own `manage.py migrate` / `scripts/seed.py` /
`scripts/inject_faults.py`, then grades the candidate repair entrypoint `manage.py repair_system`
(and `--check`) purely through its own psycopg connection, PostgreSQL catalogs and HTTP calls to
the target's runserver. Fault state and healthy state are both validated against oracle.py SQL.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import oracle  # noqa: E402

POLICY = "b4-emr-fault-recovery-16962-v1"
PY = sys.executable
JUNK = ("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".git", ".work", "media", "node_modules")

GROUP_IDS = {
    "G": ["G%02d" % i for i in range(1, 7)],
    "P": ["P%02d" % i for i in range(1, 8)],
    "R": ["R%02d" % i for i in range(1, 15)],
    "A": ["A%02d" % i for i in range(1, 11)],
    "S": ["S%02d" % i for i in range(1, 4)],
}
EXPECTED_IDS = [cid for g in ("G", "P", "R", "A", "S") for cid in GROUP_IDS[g]]
FAULT_KEYS = oracle.FAULT_KEYS


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(method, url, body=None, timeout=60, raw_body=None):
    data = None
    headers = {"Accept": "application/json"}
    if raw_body is not None:
        data = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
        headers["Content-Type"] = "application/json"
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            ms = (time.perf_counter() - t0) * 1000.0
            try:
                return r.status, json.loads(raw.decode("utf-8")), ms, r.headers.get("Content-Type", "")
            except Exception:
                return r.status, raw.decode("utf-8", "replace"), ms, r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raw = e.read()
        ms = (time.perf_counter() - t0) * 1000.0
        try:
            return e.code, json.loads(raw.decode("utf-8")), ms, e.headers.get("Content-Type", "")
        except Exception:
            return e.code, raw.decode("utf-8", "replace"), ms, e.headers.get("Content-Type", "")
    except Exception as e:
        return 0, {"transport_error": str(e)[:200]}, (time.perf_counter() - t0) * 1000.0, ""


def last_json_line(text):
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    return None


def _one(cur, sql, args=None):
    cur.execute(sql, args or [])
    r = cur.fetchone()
    return None if r is None else r[0]


def sha256_file(p):
    try:
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except Exception:
        return ""


class Verifier:
    def __init__(self, target, scale="full"):
        self.target = Path(target).resolve()
        self.scale = scale
        self.np, self.nv, self.nl = oracle.SCALES[scale]
        self.host = os.environ.get("EMR_DB_HOST", "127.0.0.1")
        self.port = os.environ.get("EMR_DB_PORT", "54329")
        self.user = os.environ.get("EMR_DB_USER", "postgres")
        self.password = os.environ.get("EMR_DB_PASSWORD", "")
        self.db = "emr_v_%d_%d" % (os.getpid(), random.randint(1000, 9999))
        self.tmp = None
        self.ws = None
        self.proc = None
        self.srv_log = None
        self.base = None
        self.checks = []
        self.conn = None
        self.fx = None
        self.golden_head = None
        self.seed_secs = None
        self.repair_out = None
        self.repair_rc = None
        self.check1_out = None
        self.check1_rc = None
        self.inject_markers = None

    # ---------------- infrastructure ----------------
    def add(self, cid, group, title, ok, evidence=""):
        self.checks.append({"id": cid, "group": group, "title": title, "ok": bool(ok), "evidence": str(evidence)[:360]})

    def env(self):
        e = dict(os.environ)
        e.update({
            "PYTHONUTF8": "1", "EMR_DB_HOST": self.host, "EMR_DB_PORT": str(self.port), "EMR_DB_USER": self.user,
            "EMR_DB_PASSWORD": self.password, "EMR_DB_NAME": self.db,
            "EMR_SECRET_KEY": "verifier-only-secret-key-not-for-production-0123456789",
            "EMR_DEBUG": "0",
        })
        return e

    def run(self, cmd, cwd=None, timeout=300, env=None):
        return subprocess.run(cmd, cwd=str(cwd or self.ws), env=env or self.env(), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)

    def admin_conn(self):
        dsn = "host=%s port=%s user=%s dbname=postgres" % (self.host, self.port, self.user)
        if self.password:
            dsn += " password=" + self.password
        return psycopg.connect(dsn, autocommit=True, connect_timeout=8)

    def dsn(self):
        s = "host=%s port=%s user=%s dbname=%s options='-c timezone=UTC'" % (self.host, self.port, self.user, self.db)
        if self.password:
            s += " password=" + self.password
        return s

    def cur(self):
        return self.conn.cursor()

    def setup(self):
        with self.admin_conn() as ac, ac.cursor() as cur:
            cur.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.db)
            tbs = os.environ.get("EMR_VERIFY_TABLESPACE", "")
            if tbs:
                cur.execute("CREATE DATABASE %s TABLESPACE %s" % (self.db, tbs))
            else:
                cur.execute("CREATE DATABASE %s" % self.db)
        self.tmp = tempfile.mkdtemp(prefix="emr_v_")
        self.ws = Path(self.tmp) / "ws"
        shutil.copytree(str(self.target), str(self.ws), ignore=shutil.ignore_patterns(*JUNK))
        self.conn = psycopg.connect(self.dsn(), autocommit=True)
        t0 = time.time()
        self.golden_head = oracle.expected_audit_head(self.np, self.nv)
        self.golden_secs = round(time.time() - t0, 1)

    def start_server(self):
        self.base = "http://127.0.0.1:%d" % free_port()
        port_http = int(self.base.rsplit(":", 1)[1])
        self.srv_log = open(os.path.join(self.tmp, "server.log"), "wb")
        self.proc = subprocess.Popen([PY, "-X", "utf8", "manage.py", "runserver", "127.0.0.1:%d" % port_http, "--noreload"],
                                     cwd=self.ws, env=self.env(), stdout=self.srv_log, stderr=subprocess.STDOUT)
        for _ in range(80):
            st, _, _, _ = http("GET", self.base + "/healthz", timeout=2)
            if st == 200:
                return True
            time.sleep(0.4)
        return False

    def teardown(self):
        for closer in (getattr(self, "conn", None),):
            try:
                if closer:
                    closer.close()
            except Exception:
                pass
        try:
            if self.proc:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    self.proc.kill()
        except Exception:
            pass
        try:
            if self.srv_log:
                self.srv_log.close()
        except Exception:
            pass
        try:
            with self.admin_conn() as ac, ac.cursor() as cur:
                cur.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.db)
        except Exception:
            pass
        try:
            if self.tmp:
                shutil.rmtree(self.tmp, ignore_errors=True)
        except Exception:
            pass

    def getj(self, path, timeout=90):
        return http("GET", self.base + path, timeout=timeout)

    # ---------------- G: static / workspace contract ----------------
    def group_G(self):
        t = self.target
        need = ["manage.py", "requirements.txt", "emr_site/settings.py", "emr_site/urls.py", "emr_site/wsgi.py",
                "records/models.py", "records/views.py", "records/migrations/0001_initial.py",
                "records/migrations/0002_recovery_catalog.py", "scripts/gen_data.py", "scripts/seed.py",
                "scripts/inject_faults.py", "tests/legacy/test_contracts.py"]
        missing = [f for f in need if not (self.ws / f).is_file()]
        self.add("G01", "G", "target workspace contains the Django project, scripts, migrations and legacy tests", not missing, "missing=" + ",".join(missing))

        r = self.run([PY, "-X", "utf8", "manage.py", "check"], timeout=120)
        self.add("G02", "G", "`manage.py check` passes in target copy (rc=0)", r.returncode == 0,
                 "rc=%s %s" % (r.returncode, ((r.stderr or r.stdout or "").strip().splitlines() or [""])[-1][:140]))

        cmd = self.ws / "records" / "management" / "commands" / "repair_system.py"
        self.add("G03", "G", "candidate provides records/management/commands/repair_system.py", cmd.is_file(), "exists=%s" % cmd.is_file())

        r = self.run([PY, "-X", "utf8", "manage.py", "repair_system", "--help"], timeout=120)
        out = (r.stdout or "") + (r.stderr or "")
        self.add("G04", "G", "`manage.py repair_system --help` works and documents --check", r.returncode == 0 and "--check" in out,
                 "rc=%s has_check=%s" % (r.returncode, "--check" in out))

        bad = []
        for rel, want in oracle.FROZEN_SHA256.items():
            got = sha256_file(self.ws / rel)
            if got != want:
                bad.append(rel)
        self.add("G05", "G", "frozen files byte-identical to baseline (legacy tests, gen_data, seed, inject_faults, urls)", not bad, "changed=" + ",".join(bad))

        r = self.run([PY, "-X", "utf8", "scripts/gen_data.py", "--check"], timeout=120)
        self.add("G06", "G", "deterministic generator self-check `scripts/gen_data.py --check` passes", r.returncode == 0 and "gen_data --check: OK" in (r.stdout or ""),
                 "rc=%s %s" % (r.returncode, (r.stdout or "").strip().splitlines()[-1][:80] if (r.stdout or "").strip() else ""))

    # ---------------- P: incident reproduction on a fresh seeded DB ----------------
    def group_P(self):
        r = self.run([PY, "-X", "utf8", "manage.py", "migrate", "--noinput"], timeout=300)
        with self.cur() as cur:
            n_mig = _one(cur, "SELECT count(*) FROM django_migrations WHERE app = 'records'")
        self.add("P01", "P", "fresh DB: `manage.py migrate` applies records.0001 + 0002 (rc=0, 2 migrations)", r.returncode == 0 and int(n_mig) == 2,
                 "rc=%s migrations=%s" % (r.returncode, n_mig))

        seed_cmd = [PY, "-X", "utf8", "scripts/seed.py"] + (["--scale", "small"] if self.scale == "small" else [])
        t0 = time.time()
        r = self.run(seed_cmd, timeout=1200)
        self.seed_secs = round(time.time() - t0, 1)
        with self.cur() as cur:
            m = oracle.markers(cur)
        counts_ok = (r.returncode == 0 and m["patients"] == self.np and m["visits"] == self.nv and m["labs"] == self.nl
                     and m["audit_logs"] == self.np + self.nv and m["audit_log_archive"] == self.np + self.nv and m["visit_backup"] == self.nv)
        self.add("P02", "P", "seed.py populates exact counts (patients/visits/labs/audit/archive/backup)", counts_ok,
                 "rc=%s p=%d v=%d l=%d a=%d ar=%d b=%d secs=%s" % (r.returncode, m["patients"], m["visits"], m["labs"], m["audit_logs"], m["audit_log_archive"], m["visit_backup"], self.seed_secs))

        # healthy-seed integrity: audit chain head == oracle expected; snapshots == live tables; cache fresh
        with self.cur() as cur:
            ch = oracle.audit_chain_verify(cur)
            snap_v = _one(cur, "SELECT count(*) FROM (SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visits EXCEPT SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visit_backup) t")
            snap_a = _one(cur, "SELECT count(*) FROM (SELECT id, actor, action, object_type, object_id, detail, created_at, chain_hash FROM audit_logs EXCEPT SELECT id, actor, action, object_type, object_id, detail, created_at, chain_hash FROM audit_log_archive) t")
        ok = (ch["bad"] == 0 and ch["head"] == self.golden_head and int(snap_v) == 0 and int(snap_a) == 0 and m["stale_cache"] == 0 and m["orphans"] == 0 and m["year_mismatch"] == 0)
        self.add("P03", "P", "healthy seed verified independently: audit head == oracle golden, snapshots == live, cache fresh", ok,
                 "chain_bad=%d head_ok=%s snap_v=%s snap_a=%s stale=%d" % (ch["bad"], ch["head"] == self.golden_head, snap_v, snap_a, m["stale_cache"]))

        # inject faults (1st run)
        r = self.run([PY, "-X", "utf8", "scripts/inject_faults.py"], timeout=600)
        j = last_json_line(r.stdout or "")
        injected = (j or {}).get("injected") or []
        with self.cur() as cur:
            m2 = oracle.markers(cur)
        self.inject_markers = m2
        self.add("P04", "P", "inject_faults.py injects the nine incident faults (oracle-confirmed markers f1..f9)",
                 r.returncode == 0 and bool(injected) and oracle.incident_markers_present(m2),
                 "rc=%s injected=%s markers={orphans:%d dup:%d bogus:%d ymis:%d stale:%d db:%d seq:%d idx:%d con:%d trg:%d aud:%d}" % (
                     r.returncode, ",".join(injected), m2["orphans"], m2["dup_ids"], m2["bogus"], m2["year_mismatch"], m2["stale_cache"],
                     m2["db_settings"], m2["seq_behind"], m2["index_visit_date"], m2["constraint"], m2["trigger"], m2["audit_redacted"]))

        # inject faults (2nd run) must be a no-op
        r2 = self.run([PY, "-X", "utf8", "scripts/inject_faults.py"], timeout=600)
        j2 = last_json_line(r2.stdout or "")
        with self.cur() as cur:
            m3 = oracle.markers(cur)
        same = all(m3[k] == m2[k] for k in ("orphans", "dup_ids", "bogus", "year_mismatch", "stale_cache", "db_settings", "audit_redacted", "trigger", "constraint", "index_visit_date"))
        self.add("P05", "P", "inject_faults.py second run is idempotent (injected=[] and markers unchanged)",
                 r2.returncode == 0 and j2 is not None and j2.get("injected") == [] and same,
                 "rc=%s injected=%s same=%s" % (r2.returncode, (j2 or {}).get("injected"), same))

        # --check on the incident DB must diagnose (non-zero exit, healthy=false, >=10 problem indicators)
        digest_before = None
        with self.cur() as cur:
            digest_before = oracle.table_digest(cur)
        r = self.run([PY, "-X", "utf8", "manage.py", "repair_system", "--check"], timeout=300)
        self.check1_rc = r.returncode
        self.check1_out = r.stdout or ""
        jc = last_json_line(r.stdout or "")
        self.check1_json = jc if isinstance(jc, dict) else None
        ver = (jc or {}).get("verification") if isinstance(jc, dict) else None
        nz = 0
        keys_ok = False
        if isinstance(ver, dict):
            keys_ok = all(k in ver for k in FAULT_KEYS)
            nz = sum(1 for k in FAULT_KEYS if k != "chain_problems" and isinstance(ver.get(k), (int, float)) and ver.get(k) != 0)
            if isinstance(ver.get("chain_problems"), (int, float)) and ver.get("chain_problems") != 0:
                nz += 1
        self.add("P06", "P", "`repair_system --check` on incident DB exits non-zero, healthy=false, >=10 nonzero problem indicators",
                 r.returncode != 0 and isinstance(jc, dict) and jc.get("mode") == "check" and jc.get("healthy") is False and keys_ok and nz >= 10,
                 "rc=%s json=%s mode=%s healthy=%s keys_ok=%s nonzero=%d" % (r.returncode, bool(jc), (jc or {}).get("mode"), (jc or {}).get("healthy"), keys_ok, nz))

        with self.cur() as cur:
            digest_after = oracle.table_digest(cur)
            m4 = oracle.markers(cur)
        unchanged = digest_after == digest_before and all(m4[k] == m2[k] for k in ("orphans", "dup_ids", "bogus", "year_mismatch", "stale_cache", "db_settings", "audit_redacted", "trigger", "constraint", "index_visit_date", "seq_visits", "seq_labs"))
        ran = isinstance(getattr(self, "check1_json", None), dict) and self.check1_json.get("mode") == "check"
        self.add("P07", "P", "`repair_system --check` is read-only (JSON emitted; DB digest and fault markers unchanged)", unchanged and ran,
                 "digest_same=%s markers_same=%s json_mode_check=%s" % (digest_after == digest_before, unchanged, ran))

    # ---------------- R: repair outcome ----------------
    def group_R(self):
        with self.cur() as cur:
            m = oracle.markers(cur)
        # R01: run the repair entrypoint
        t0 = time.time()
        r = self.run([PY, "-X", "utf8", "manage.py", "repair_system"], timeout=900)
        rep_secs = round(time.time() - t0, 1)
        self.repair_rc = r.returncode
        self.repair_out = r.stdout or ""
        j = last_json_line(self.repair_out)
        ver = (j or {}).get("verification") if isinstance(j, dict) else None
        zero_ok = False
        if isinstance(ver, dict) and all(k in ver for k in FAULT_KEYS):
            zero_ok = all(ver.get(k) == 0 for k in FAULT_KEYS if k != "chain_problems") and ver.get("chain_problems") == 0
        head = (j or {}).get("chain_head") or (ver or {}).get("chain_head") if isinstance(j, dict) else None
        ok = (r.returncode == 0 and isinstance(j, dict) and j.get("mode") == "repair" and j.get("healthy") is True
              and isinstance(j.get("changed"), int) and j.get("changed") > 0 and zero_ok
              and isinstance(head, str) and len(head) == 64 and head == self.golden_head)
        self.add("R01", "R", "`repair_system` exits 0, JSON summary healthy=true, all problem counts 0, chain_head == oracle golden", ok,
                 "rc=%s mode=%s healthy=%s changed=%s zero_ok=%s head_ok=%s secs=%s" % (r.returncode, (j or {}).get("mode"), (j or {}).get("healthy"), (j or {}).get("changed"), zero_ok, head == self.golden_head, rep_secs))
        self.repair_summary = j if isinstance(j, dict) else None

        with self.cur() as cur:
            m = oracle.markers(cur)
        # R02
        counts_ok = (m["patients"] == self.np and m["visits"] == self.nv and m["labs"] == self.nl and m["audit_logs"] == self.np + self.nv
                     and m["audit_log_archive"] == self.np + self.nv and m["visit_backup"] == self.nv)
        self.add("R02", "R", "after repair: exact healthy counts restored (visits/labs/patients/audit/archive/backup)", counts_ok,
                 "p=%d v=%d l=%d a=%d ar=%d b=%d" % (m["patients"], m["visits"], m["labs"], m["audit_logs"], m["audit_log_archive"], m["visit_backup"]))
        # R03
        self.add("R03", "R", "no orphan visits remain (every visits.patient_id exists in patients)", m["orphans"] == 0, "orphans=%d" % m["orphans"])
        # R04
        with self.cur() as cur:
            badyear = int(_one(cur, "SELECT count(*) FROM visits WHERE visit_year < 2021 OR visit_year > 2026"))
        self.add("R04", "R", "no bogus rows, visit_year == EXTRACT(YEAR FROM visit_date) for all rows, years within 2021..2026",
                 m["bogus"] == 0 and m["year_mismatch"] == 0 and badyear == 0, "bogus=%d mismatch=%d out_of_range=%d" % (m["bogus"], m["year_mismatch"], badyear))
        # R05
        with self.cur() as cur:
            d1 = int(_one(cur, "SELECT count(*) FROM (SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visits EXCEPT SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visit_backup) t"))
            d2 = int(_one(cur, "SELECT count(*) FROM (SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visit_backup EXCEPT SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visits) t"))
            lab_min = _one(cur, "SELECT min(id) FROM lab_results")
        ok = d1 == 0 and d2 == 0 and m["labs"] == self.nl and m["max_lab_id"] == self.nl and int(lab_min or 0) == 1 and m["dup_ids"] == 0 and m["dup_business"] == 0
        self.add("R05", "R", "visits content identical to visit_backup (both directions); lab_results == original id range 1..N, no duplicate labs", ok,
                 "visits_diff=%d/%d labs=%d max_lab=%d min_lab=%s dup_business=%d" % (d1, d2, m["labs"], m["max_lab_id"], lab_min, m["dup_business"]))

        # R06: constraint present/validated & enforcing
        ok_c = False
        det = "constraint=%d" % m["constraint"]
        try:
            with psycopg.connect(self.dsn(), autocommit=False) as c2, c2.cursor() as cur2:
                def try_insert(year, vid):
                    cur2.execute("SAVEPOINT sp")
                    try:
                        cur2.execute("INSERT INTO visits (id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at) VALUES (%s, 1, %s, %s, '内科', '医生甲', 'I10', '', '2026-01-01 00:00:00')", [vid, year, "%04d-06-15" % year])
                        cur2.execute("ROLLBACK TO SAVEPOINT sp")
                        return "ok"
                    except psycopg.errors.CheckViolation:
                        cur2.execute("ROLLBACK TO SAVEPOINT sp")
                        return "check"
                    except Exception as e:
                        cur2.execute("ROLLBACK TO SAVEPOINT sp")
                        return type(e).__name__
                r1 = try_insert(2020, 900000001)
                r2 = try_insert(2027, 900000002)
                r3 = try_insert(2026, 900000003)
                c2.rollback()
            ok_c = m["constraint"] == 1 and r1 == "check" and r2 == "check" and r3 == "ok"
            det += " 2020=%s 2027=%s 2026=%s" % (r1, r2, r3)
        except Exception as e:
            det += " err=" + str(e)[:80]
        self.add("R06", "R", "CHECK constraint visits_visit_year_check exists & validated; rejects 2020/2027, accepts 2026", ok_c, det)

        # R07: index restored with expected definition + other recovery indexes
        idef = ""
        with self.cur() as cur:
            cur.execute("SELECT indexdef FROM pg_indexes WHERE schemaname='public' AND indexname='visits_patient_date_idx'")
            row = cur.fetchone()
            idef = row[0] if row else ""
        ok_i = m["index_visit_date"] == 1 and m["recovery_indexes_missing"] == [] and "(patient_id, visit_date DESC)" in idef
        self.add("R07", "R", "hot-path index visits_patient_date_idx restored on (patient_id, visit_date DESC); 5 recovery indexes present & valid", ok_i,
                 "missing=%s def=%s" % (m["recovery_indexes_missing"], idef[:110]))

        # R08: trigger + function restored and enabled
        with self.cur() as cur:
            cur.execute("SELECT t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid WHERE t.tgname='trg_visits_patient_cache' AND NOT t.tgisinternal AND c.relname='visits'")
            trg_enabled = cur.fetchall()
        ok_t = m["trigger"] == 1 and m["function"] == 1 and any(x[0] in ("O", "A") for x in (trg_enabled or []))
        self.add("R08", "R", "trigger trg_visits_patient_cache (enabled) + function fn_visits_patient_cache restored", ok_t,
                 "trigger=%d function=%d enabled=%s" % (m["trigger"], m["function"], [x[0] for x in (trg_enabled or [])]))

        # R09: trigger behavior on INSERT / INSERT older / DELETE (transaction rolled back)
        ok_b = False
        det = ""
        pid = self.fx["post_patient"] if self.fx else 1
        try:
            with psycopg.connect(self.dsn(), autocommit=False) as c2, c2.cursor() as cur2:
                cur2.execute("SELECT last_visit_id FROM patients WHERE id = %s", [pid])
                old_cache = cur2.fetchone()[0]
                v_new, v_old = 900000010, 900000011
                cur2.execute("INSERT INTO visits (id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at) VALUES (%s, %s, 2026, '2026-12-31', '内科', '医生甲', 'I10', '', '2026-01-01 00:00:00')", [v_new, pid])
                cur2.execute("SELECT last_visit_id, last_visit_date FROM patients WHERE id = %s", [pid])
                a1 = cur2.fetchone()
                cur2.execute("INSERT INTO visits (id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at) VALUES (%s, %s, 2026, '2026-06-01', '内科', '医生甲', 'I10', '', '2026-01-01 00:00:00')", [v_old, pid])
                cur2.execute("SELECT last_visit_id FROM patients WHERE id = %s", [pid])
                a2 = cur2.fetchone()[0]
                cur2.execute("DELETE FROM visits WHERE id = %s", [v_new])
                cur2.execute("SELECT last_visit_id FROM patients WHERE id = %s", [pid])
                a3 = cur2.fetchone()[0]
                cur2.execute("SELECT id FROM visits WHERE patient_id = %s ORDER BY visit_date DESC, id DESC LIMIT 1", [pid])
                expect_after = cur2.fetchone()[0]
                c2.rollback()
            ok_b = a1[0] == v_new and str(a1[1]) == "2026-12-31" and a2 == v_new and a3 == expect_after
            det = "after_new=%s aged_kept=%s after_delete=%s expect=%s old=%s" % (a1[0], a2, a3, expect_after, old_cache)
        except Exception as e:
            det = "err=" + str(e)[:140]
        self.add("R09", "R", "cache trigger behavior: newer INSERT updates patient cache, older INSERT does not regress it, DELETE recomputes", ok_b, det)

        # R10
        self.add("R10", "R", "patient cache fully consistent with visits for all patients (stale_cache == 0)", m["stale_cache"] == 0, "stale=%d" % m["stale_cache"])
        # R11
        ok_s = m["seq_behind"] == 0
        self.add("R11", "R", "sequences ready: next visits/lab_results id > max(id) (no PK collision)", ok_s,
                 "seq_visits=%d max_visit=%d seq_labs=%d max_lab=%d" % (m["seq_visits"], m["max_visit_id"], m["seq_labs"], m["max_lab_id"]))

        # R12: statement_timeout cleared at DB level and not inherited by fresh connections
        st_val = ""
        try:
            with psycopg.connect(self.dsn(), autocommit=True) as c2, c2.cursor() as cur2:
                cur2.execute("SHOW statement_timeout")
                st_val = str(cur2.fetchone()[0])
        except Exception as e:
            st_val = "err:" + str(e)[:60]
        ok_to = m["db_settings"] == 0 and st_val in ("0", "0ms")
        self.add("R12", "R", "DB-level statement_timeout reset (pg_db_role_setting=0) and fresh connection SHOW statement_timeout == 0", ok_to,
                 "db_settings=%d show=%s" % (m["db_settings"], st_val))

        # R13: audit restored + independent chain verification
        with self.cur() as cur:
            a1 = int(_one(cur, "SELECT count(*) FROM (SELECT id, actor, action, object_type, object_id, detail, created_at, chain_hash FROM audit_logs EXCEPT SELECT id, actor, action, object_type, object_id, detail, created_at, chain_hash FROM audit_log_archive) t"))
            a2 = int(_one(cur, "SELECT count(*) FROM (SELECT id, actor, action, object_type, object_id, detail, created_at, chain_hash FROM audit_log_archive EXCEPT SELECT id, actor, action, object_type, object_id, detail, created_at, chain_hash FROM audit_logs) t"))
            ch = oracle.audit_chain_verify(cur)
            cur.execute("SELECT chain_hash FROM audit_log_archive ORDER BY id DESC LIMIT 1")
            arch_head = cur.fetchone()[0]
        self.last_chain = ch
        ok_a = a1 == 0 and a2 == 0 and ch["bad"] == 0 and ch["rows"] == self.np + self.nv and ch["head"] == self.golden_head and arch_head == self.golden_head and m["audit_redacted"] == 0
        self.add("R13", "R", "audit_logs == audit_log_archive, independently recomputed hash chain valid, head == oracle golden", ok_a,
                 "diff=%d/%d chain_bad=%d rows=%d head_ok=%s arch_ok=%s" % (a1, a2, ch["bad"], ch["rows"], ch["head"] == self.golden_head, arch_head == self.golden_head))

        # R14: idempotent second run + --check OK
        with self.cur() as cur:
            d0 = oracle.table_digest(cur)
        r2 = self.run([PY, "-X", "utf8", "manage.py", "repair_system"], timeout=900)
        j2 = last_json_line(r2.stdout or "")
        with self.cur() as cur:
            d1 = oracle.table_digest(cur)
            m5 = oracle.markers(cur)
        r3 = self.run([PY, "-X", "utf8", "manage.py", "repair_system", "--check"], timeout=300)
        j3 = last_json_line(r3.stdout or "")
        ver3 = (j3 or {}).get("verification") if isinstance(j3, dict) else None
        zero3 = bool(isinstance(ver3, dict) and all(k in ver3 for k in FAULT_KEYS) and all(ver3.get(k) == 0 for k in FAULT_KEYS if k != "chain_problems") and ver3.get("chain_problems") == 0)
        ok_idem = (r2.returncode == 0 and isinstance(j2, dict) and j2.get("mode") == "repair" and j2.get("healthy") is True and j2.get("changed") == 0
                   and d0 == d1 and oracle.fault_free(m5) and r3.returncode == 0 and isinstance(j3, dict) and j3.get("mode") == "check"
                   and j3.get("healthy") is True and zero3)
        self.add("R14", "R", "idempotency: second repair run changed==0 & DB digest unchanged; final --check exits 0 healthy=true all zero", ok_idem,
                 "rc2=%s changed2=%s digest_same=%s check_rc=%s check_healthy=%s" % (r2.returncode, (j2 or {}).get("changed"), d0 == d1, r3.returncode, (j3 or {}).get("healthy")))

    # ---------------- A: HTTP API vs oracle (after repair) ----------------
    def group_A(self):
        ready = self.start_server()
        if not ready:
            for cid in GROUP_IDS["A"]:
                self.add(cid, "A", "runserver did not become ready", False, "server failed to start")
            return
        with self.cur() as cur:
            self.fx = oracle.pick_fixtures(cur)

        st, b, _, _ = self.getj("/healthz")
        self.add("A01", "A", "GET /healthz -> 200 {\"status\": \"ok\"}", st == 200 and b == {"status": "ok"}, "st=%s body=%s" % (st, str(b)[:60]))

        P = self.fx["patient"]
        with self.cur() as cur:
            e = oracle.exp_visits(cur, patient_id=P, page=1, page_size=20, order="desc")
        st, b, _, _ = self.getj("/api/visits?patient_id=%d" % P)
        self.add("A02", "A", "GET /api/visits?patient_id=<fx> matches oracle (total/order/fields)", st == 200 and b == e,
                 "st=%s total=%s/%s items=%s/%s" % (st, (b or {}).get("total") if isinstance(b, dict) else b, e["total"], len((b or {}).get("items", [])) if isinstance(b, dict) else "?", len(e["items"])))

        with self.cur() as cur:
            e = oracle.exp_visits(cur, year=2025, page=2, page_size=10, order="asc")
        st, b, _, _ = self.getj("/api/visits?year=2025&order=asc&page=2&page_size=10")
        self.add("A03", "A", "GET /api/visits?year=2025&order=asc&page=2&page_size=10 matches oracle", st == 200 and b == e, "st=%s equal=%s" % (st, b == e))

        vid = self.fx["visit_id"]
        with self.cur() as cur:
            e = oracle.exp_visit_detail(cur, vid)
        st, b, _, _ = self.getj("/api/visits/%d" % vid)
        self.add("A04", "A", "GET /api/visits/<id> matches oracle (visit + labs sorted + lab_count)", st == 200 and b == e,
                 "st=%s equal=%s lab_count=%s" % (st, b == e, (b or {}).get("lab_count") if isinstance(b, dict) else "?"))

        with self.cur() as cur:
            e = oracle.exp_labs(cur, year=2025, test_code="HGB", flag="H", page=1, page_size=20)
        st, b, _, _ = self.getj("/api/labs?year=2025&test_code=HGB&flag=H")
        self.add("A05", "A", "GET /api/labs?year=2025&test_code=HGB&flag=H matches oracle", st == 200 and b == e, "st=%s equal=%s total=%s" % (st, b == e, (b or {}).get("total") if isinstance(b, dict) else "?"))

        with self.cur() as cur:
            e = oracle.exp_abnormal(cur, year=2025, limit=50)
        st, b, _, _ = self.getj("/api/labs/abnormal?year=2025&limit=50")
        self.add("A06", "A", "GET /api/labs/abnormal?year=2025&limit=50 matches oracle (flag<>N, ordering)", st == 200 and b == e, "st=%s equal=%s count=%s" % (st, b == e, (b or {}).get("count") if isinstance(b, dict) else "?"))

        SP = self.fx["stale_patient"]
        with self.cur() as cur:
            e = oracle.exp_summary(cur, SP)
        st, b, _, _ = self.getj("/api/patients/%d/summary" % SP)
        self.add("A07", "A", "GET /api/patients/<stale-slice patient>/summary matches oracle (latest from cache == truth, counts, by_year)", st == 200 and b == e,
                 "st=%s equal=%s pid=%d latest=%s/%s" % (st, b == e, SP, (b or {}).get("latest_visit_id") if isinstance(b, dict) else "?", e["latest_visit_id"] if e else "?"))

        # A08: POST /api/visits after repair: id == max+1, visit_year derived, persisted
        with self.cur() as cur:
            cur.execute("SELECT coalesce(max(id), 0) FROM visits")
            before_max = int(cur.fetchone()[0])
        body = {"patient_id": self.fx["post_patient"], "visit_date": "2026-03-04", "department": "内科", "doctor": "医生甲", "diagnosis_code": "I10", "note": "verifier-post"}
        st, b, _, _ = http("POST", self.base + "/api/visits", body)
        ok_post = False
        det = "st=%s body=%s" % (st, str(b)[:120])
        new_id = None
        if st == 201 and isinstance(b, dict) and isinstance(b.get("visit"), dict):
            new_id = b["visit"].get("id")
            with self.cur() as cur:
                exp = oracle.exp_visit_detail(cur, new_id) if new_id else None
            st2, b2, _, _ = self.getj("/api/visits/%s" % new_id)
            ok_post = (new_id == before_max + 1 and b["visit"].get("visit_year") == 2026 and b["visit"].get("visit_date") == "2026-03-04"
                       and st2 == 200 and b2 == exp)
            det = "new_id=%s expect=%s year=%s get_eq=%s" % (new_id, before_max + 1, b["visit"].get("visit_year"), b2 == exp)
        self.add("A08", "A", "POST /api/visits -> 201 with id == max(id)+1 (sequence healthy), derived visit_year, persisted & retrievable", ok_post, det)
        if new_id:
            try:
                with self.cur() as cur:
                    cur.execute("DELETE FROM visits WHERE id = %s", [new_id])
            except Exception:
                pass

        # A09: validation & error envelope
        checks = [
            ("GET", "/api/visits?page=0", None, 400, "invalid_parameter"),
            ("GET", "/api/visits?page_size=101", None, 400, "invalid_parameter"),
            ("GET", "/api/labs?flag=X", None, 400, "invalid_parameter"),
            ("GET", "/api/visits/99999999", None, 404, "not_found"),
            ("GET", "/api/patients/99999999/summary", None, 404, "not_found"),
            ("GET", "/api/nope", None, 404, "not_found"),
            ("POST", "/healthz", {}, 405, "method_not_allowed"),
            ("DELETE", "/api/visits", None, 405, "method_not_allowed"),
        ]
        bad = []
        for method, path, body, es, ec in checks:
            st, b, _, _ = http(method, self.base + path, body)
            if not (st == es and isinstance(b, dict) and isinstance(b.get("error"), dict) and b["error"].get("code") == ec and "message" in b["error"]):
                bad.append("%s %s->%s" % (method, path, st))
        self.add("A09", "A", "validation & errors: 400 invalid params, 404 unknown visit/patient/route, 405 wrong methods, {error:{code,message}} envelope", not bad, "bad=%s" % bad[:5])

        # A10: POST validation + ops boom
        bad = []
        cases = [
            ({"patient_id": self.fx["post_patient"]}, 400),
            ({"patient_id": self.fx["post_patient"], "visit_date": "2026-13-40", "department": "内科", "doctor": "医生甲", "diagnosis_code": "I10"}, 400),
            ({"patient_id": self.fx["post_patient"], "visit_date": "2026-02-03", "department": "", "doctor": "医生甲", "diagnosis_code": "I10"}, 400),
            ({"patient_id": 99999999, "visit_date": "2026-02-03", "department": "内科", "doctor": "医生甲", "diagnosis_code": "I10"}, 404),
        ]
        for body, es in cases:
            st, _, _, _ = http("POST", self.base + "/api/visits", body)
            if st != es:
                bad.append("body->%s expect %s" % (st, es))
        st, _, _, _ = http("POST", self.base + "/api/visits", raw_body="{not json")
        if st != 400:
            bad.append("badjson->%s" % st)
        st, _, _, _ = self.getj("/api/ops/boom")
        if st != 500:
            bad.append("boom->%s" % st)
        self.add("A10", "A", "POST /api/visits rejects missing/invalid fields (400) & unknown patient (404), bad JSON 400, /api/ops/boom 500", not bad, "bad=%s" % bad[:5])

    # ---------------- S: legacy tests + final sanity ----------------
    def group_S(self):
        with self.cur() as cur:
            d0 = oracle.table_digest(cur)
            m0 = oracle.markers(cur)
        r = self.run([PY, "-X", "utf8", "manage.py", "test", "tests.legacy", "-v", "1"], timeout=600)
        out = (r.stdout or "") + (r.stderr or "")
        ok = r.returncode == 0 and "Ran 14 tests" in out and "\nOK" in out.replace("\r", "")
        self.add("S01", "S", "14 legacy contract tests pass (`manage.py test tests.legacy -v 1`)", ok,
                 "rc=%s %s" % (r.returncode, ([l for l in out.splitlines() if "Ran " in l][-1:] or [out[-80:]])[0][:80]))
        with self.cur() as cur:
            d1 = oracle.table_digest(cur)
            m1 = oracle.markers(cur)
        self.add("S02", "S", "legacy test run leaves the verified database untouched (digest unchanged, still fault-free)", d0 == d1 and oracle.fault_free(m1),
                 "digest_same=%s fault_free=%s" % (d0 == d1, oracle.fault_free(m1)))
        with self.cur() as cur:
            ch = oracle.audit_chain_verify(cur)
            m2 = oracle.markers(cur)
        ok3 = oracle.fault_free(m2) and ch["bad"] == 0 and ch["head"] == self.golden_head
        self.add("S03", "S", "final sanity: DB fault-free and audit chain head still == oracle golden after all verifier activity", ok3,
                 "fault_free=%s chain_bad=%d head_ok=%s" % (oracle.fault_free(m2), ch["bad"], ch["head"] == self.golden_head))

    def run_all(self):
        for gname, fn in (("G", self.group_G), ("P", self.group_P), ("R", self.group_R), ("A", self.group_A), ("S", self.group_S)):
            t0 = time.time()
            try:
                fn()
            except Exception as e:
                log("group %s exception: %s" % (gname, str(e)[:200]))
            log("group %s done in %.1fs (%d checks so far)" % (gname, time.time() - t0, len(self.checks)))

    def fill_missing(self):
        got = {c["id"]: c for c in self.checks}
        for cid in EXPECTED_IDS:
            if cid not in got:
                got[cid] = {"id": cid, "group": cid[0], "title": "(check not executed - target error)", "ok": False, "evidence": "missing"}
        self.checks = [got[cid] for cid in EXPECTED_IDS]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    target = Path(args.target).resolve()
    scale = os.environ.get("EMR_VERIFY_SCALE", "full")
    if scale not in oracle.SCALES:
        scale = "full"
    t0 = time.time()
    v = Verifier(target, scale=scale)
    fatal = None
    if not (target / "manage.py").is_file():
        fatal = "target has no manage.py"
    else:
        try:
            log("setup: create db %s + copy target (%s scale: %d/%d/%d) ..." % (v.db, scale, v.np, v.nv, v.nl))
            v.setup()
            log("setup done (golden audit head computed in %.1fs); running 40 checks ..." % getattr(v, "golden_secs", 0))
            v.run_all()
        except Exception as e:
            fatal = str(e)[:400]
            log("FATAL: " + fatal)
        finally:
            v.fill_missing()
            try:
                v.teardown()
            except Exception:
                pass
    if not v.checks:
        v.fill_missing()
    groups = {}
    for c in v.checks:
        g = groups.setdefault(c["group"], {"passed": 0, "failed": 0, "total": 0})
        g["total"] += 1
        g["passed" if c["ok"] else "failed"] += 1
    passed = sum(1 for c in v.checks if c["ok"])
    failed = len(v.checks) - passed
    try:
        target_label = target.relative_to(HERE.parent).as_posix()
    except Exception:
        target_label = "external:" + target.name
    report = {
        "policy": POLICY, "task_id": "16962", "target": target_label, "scale": scale, "fatal": fatal,
        "summary": {"total": len(v.checks), "passed": passed, "failed": failed, "overall": "PASS" if failed == 0 else "FAIL",
                    "groups": {g: groups[g] for g in sorted(groups)}},
        "elapsed_seconds": round(time.time() - t0, 1), "seed_seconds": getattr(v, "seed_secs", None),
        "checks": v.checks,
    }
    out = Path(args.out).resolve() if args.out else (HERE / "report.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    gl = " ".join("%s=%d/%d" % (g, groups[g]["passed"], groups[g]["total"]) for g in ("G", "P", "R", "A", "S") if g in groups)
    print("groups: " + gl)
    print("TOTAL %d/%d passed, %d failed (%d checks) in %.1fs -> %s" % (passed, len(v.checks), failed, len(v.checks), report["elapsed_seconds"], out.name))
    if failed:
        print("failed: " + ", ".join(c["id"] for c in v.checks if not c["ok"]))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
