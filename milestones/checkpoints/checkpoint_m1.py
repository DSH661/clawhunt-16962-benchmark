# -*- coding: utf-8 -*-
"""M1 checkpoint: incident reproduction on the initial workspace (fresh DB, small scale) + legacy contract tests."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib

sys.path.insert(0, str(_lib.PKG / "verifier"))
import oracle  # noqa: E402


def main():
    t = _lib.read("task/TASK.md")
    docs_ok = len(t) > 3000 and all(k in t for k in ("f1_seq", "f9_timeout", "repair_system", "verification", "冻结"))
    name = "emr_ckpt_m1_%d" % os.getpid()
    _lib.make_db(name)
    env = _lib.env_with_db(name)
    det = {}
    try:
        ws = _lib.PKG / "task" / "initial"
        r = _lib.run([_lib.PY, "-X", "utf8", "manage.py", "migrate", "--noinput"], cwd=ws, env=env, timeout=180)
        det["migrate_rc"] = r.returncode
        r = _lib.run([_lib.PY, "-X", "utf8", "scripts/seed.py", "--scale", "small"], cwd=ws, env=env, timeout=300)
        det["seed_rc"] = r.returncode
        r = _lib.run([_lib.PY, "-X", "utf8", "scripts/inject_faults.py"], cwd=ws, env=env, timeout=300)
        det["inject_rc"] = r.returncode
        import psycopg
        dsn = "host=%s port=%s user=%s dbname=%s" % (env["EMR_DB_HOST"], env["EMR_DB_PORT"], env["EMR_DB_USER"], name)
        with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
            cur.execute("SET statement_timeout = 0")
            m = oracle.markers(cur)
        det["markers_present"] = oracle.incident_markers_present(m)
        det["orphans"] = m["orphans"]
        det["dup_ids"] = m["dup_ids"]
        det["bogus"] = m["bogus"]
        det["db_settings"] = m["db_settings"]
        r = _lib.run([_lib.PY, "-X", "utf8", "manage.py", "test", "tests.legacy", "-v", "1"], cwd=ws, env=env, timeout=300)
        out = (r.stdout or "") + (r.stderr or "")
        det["legacy_ok"] = r.returncode == 0 and "Ran 14 tests" in out and "OK" in out
        r = _lib.run([_lib.PY, "-X", "utf8", "scripts/gen_data.py", "--check"], cwd=ws, env=env, timeout=120)
        det["gen_data_ok"] = r.returncode == 0 and "gen_data --check: OK" in (r.stdout or "")
        ok = docs_ok and det["migrate_rc"] == 0 and det["seed_rc"] == 0 and det["inject_rc"] == 0 and det["markers_present"] and det["legacy_ok"] and det["gen_data_ok"]
        det["docs_ok"] = docs_ok
    finally:
        _lib.drop_db(name)
    _lib.finish("M1", "incident reproduction (initial workspace, small scale) + 14 legacy tests", ok, det)


if __name__ == "__main__":
    main()
