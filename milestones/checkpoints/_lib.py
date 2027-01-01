# -*- coding: utf-8 -*-
"""Shared helpers for the 5 milestone checkpoints (#16962)."""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parents[1]
PY = sys.executable


def read(rel):
    p = PKG / rel
    return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""


def load(rel):
    try:
        return json.loads(read(rel))
    except Exception:
        return None


def env_with_db(db_name=None):
    e = dict(os.environ)
    e.setdefault("PYTHONUTF8", "1")
    e.setdefault("EMR_DB_HOST", "127.0.0.1")
    e.setdefault("EMR_DB_PORT", "5432")
    e.setdefault("EMR_DB_USER", "postgres")
    e.setdefault("EMR_DB_PASSWORD", "")
    e.setdefault("EMR_SECRET_KEY", "checkpoint-only-secret")
    e.setdefault("EMR_DEBUG", "0")
    if db_name:
        e["EMR_DB_NAME"] = db_name
    else:
        e.setdefault("EMR_DB_NAME", "emr_ckpt_%d" % os.getpid())
    return e


def run(cmd, cwd=None, timeout=600, env=None):
    return subprocess.run(cmd, cwd=str(cwd or PKG), env=env or env_with_db(), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def admin_sql(sql):
    import psycopg
    host = os.environ.get("EMR_DB_HOST", "127.0.0.1")
    port = os.environ.get("EMR_DB_PORT", "5432")
    user = os.environ.get("EMR_DB_USER", "postgres")
    pwd = os.environ.get("EMR_DB_PASSWORD", "")
    dsn = "host=%s port=%s user=%s dbname=postgres" % (host, port, user)
    if pwd:
        dsn += " password=" + pwd
    with psycopg.connect(dsn, autocommit=True, connect_timeout=8) as conn, conn.cursor() as cur:
        cur.execute(sql)


def make_db(name):
    admin_sql("DROP DATABASE IF EXISTS %s WITH (FORCE)" % name)
    admin_sql("CREATE DATABASE %s" % name)


def drop_db(name):
    try:
        admin_sql("DROP DATABASE IF EXISTS %s WITH (FORCE)" % name)
    except Exception:
        pass


def finish(cid, name, ok, details):
    print(json.dumps({"id": cid, "name": name, "ok": bool(ok), "details": details}, ensure_ascii=False))
    print(("[%s] %s" % (cid, "PASS" if ok else "FAIL")))
    sys.exit(0 if ok else 1)
