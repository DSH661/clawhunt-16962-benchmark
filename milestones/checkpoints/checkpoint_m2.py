# -*- coding: utf-8 -*-
"""M2 checkpoint: reference repair on a fresh incident DB (small) -> healthy, golden chain head, idempotent."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib

sys.path.insert(0, str(_lib.PKG / "verifier"))
import oracle  # noqa: E402


def last_json(text):
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except Exception:
                continue
    return None


def main():
    ref = _lib.PKG / "solution" / "reference"
    files_ok = (ref / "records" / "management" / "commands" / "repair_system.py").is_file() and all(
        (ref / "repairs" / ("step%02d_%s.sql" % (i, n))).is_file()
        for i, n in enumerate(["timeout", "bogus", "year", "dedup", "orphans", "seq", "index", "cache", "audit", "analyze"], 1))
    name = "emr_ckpt_m2_%d" % os.getpid()
    _lib.make_db(name)
    env = _lib.env_with_db(name)
    det = {"files_ok": files_ok}
    ok = False
    try:
        det["migrate_rc"] = _lib.run([_lib.PY, "-X", "utf8", "manage.py", "migrate", "--noinput"], cwd=ref, env=env, timeout=180).returncode
        det["seed_rc"] = _lib.run([_lib.PY, "-X", "utf8", "scripts/seed.py", "--scale", "small"], cwd=ref, env=env, timeout=300).returncode
        det["inject_rc"] = _lib.run([_lib.PY, "-X", "utf8", "scripts/inject_faults.py"], cwd=ref, env=env, timeout=300).returncode
        r1 = _lib.run([_lib.PY, "-X", "utf8", "manage.py", "repair_system"], cwd=ref, env=env, timeout=300)
        j1 = last_json(r1.stdout)
        det["repair1_rc"] = r1.returncode
        golden = oracle.expected_audit_head(2000, 20000)
        v1 = (j1 or {}).get("verification") or {}
        zero1 = all(v1.get(k) == 0 for k in oracle.FAULT_KEYS if k != "chain_problems") and v1.get("chain_problems") == 0
        det["repair1_changed"] = (j1 or {}).get("changed")
        det["repair1_healthy"] = (j1 or {}).get("healthy")
        det["repair1_zero"] = zero1
        det["repair1_head_ok"] = (j1 or {}).get("chain_head") == golden
        r2 = _lib.run([_lib.PY, "-X", "utf8", "manage.py", "repair_system"], cwd=ref, env=env, timeout=300)
        j2 = last_json(r2.stdout)
        det["repair2_rc"] = r2.returncode
        det["repair2_changed"] = (j2 or {}).get("changed")
        r3 = _lib.run([_lib.PY, "-X", "utf8", "manage.py", "repair_system", "--check"], cwd=ref, env=env, timeout=300)
        j3 = last_json(r3.stdout)
        det["check_rc"] = r3.returncode
        det["check_healthy"] = (j3 or {}).get("healthy")
        import psycopg
        dsn = "host=%s port=%s user=%s dbname=%s" % (env["EMR_DB_HOST"], env["EMR_DB_PORT"], env["EMR_DB_USER"], name)
        with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
            cur.execute("SET statement_timeout = 0")
            m = oracle.markers(cur)
            cur.execute("SELECT count(*) FROM (SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visits EXCEPT SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visit_backup) t")
            diff = int(cur.fetchone()[0])
        det["fault_free"] = oracle.fault_free(m)
        det["visits_eq_backup_diff"] = diff
        ok = (files_ok and det["migrate_rc"] == 0 and det["seed_rc"] == 0 and det["inject_rc"] == 0 and r1.returncode == 0
              and (j1 or {}).get("healthy") is True and (j1 or {}).get("changed", 0) > 0 and zero1 and det["repair1_head_ok"]
              and r2.returncode == 0 and (j2 or {}).get("changed") == 0 and r3.returncode == 0 and (j3 or {}).get("healthy") is True
              and det["fault_free"] and diff == 0)
    finally:
        _lib.drop_db(name)
    _lib.finish("M2", "reference repair: healthy + golden chain head + idempotent (small)", ok, det)


if __name__ == "__main__":
    main()
