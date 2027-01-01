#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic EMR seed via PostgreSQL COPY。

Defaults (full): 100k patients / 1M visits / 1.5M labs / 1.1M audit events / 1M visit_backup rows.
Usage:
    EMR_DB_NAME=emr_dev python scripts/seed.py                 # full seed (uses settings/env)
    python scripts/seed.py --scale small                       # 2,000 / 20,000 / 30,000 for dev & tests
    python scripts/seed.py --patients 100000 --visits 1000000 --labs 1500000 --truncate
流程：截断六表 → 停用患者缓存触发器 → COPY 各表（visit_backup 与 visits 同源、
audit_log_archive 与 audit_logs 同源）→ 回溯填充患者缓存 → 重建触发器 → setval 序列 → ANALYZE。
种子生成器确定性由 scripts/gen_data.py --check 保证。
"""
import argparse
import os
import sys
import time
from array import array

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "emr_site.settings")
import django  # noqa: E402
django.setup()
import psycopg  # noqa: E402
from django.conf import settings  # noqa: E402

from scripts import gen_data  # noqa: E402

SCALE_DEFAULT = (gen_data.PATIENTS, gen_data.VISITS, gen_data.LABS)
SCALE_SMALL = (2000, 20000, 30000)


def dsn():
    db = settings.DATABASES["default"]
    return "postgresql://%s:%s@%s:%s/%s" % (db["USER"], db["PASSWORD"], db["HOST"], db["PORT"], db["NAME"])


def seed(patients, visits, labs, seed_value=gen_data.SEED, truncate=True):
    t0 = time.time()
    conn = psycopg.connect(dsn())
    conn.autocommit = False
    with conn.cursor() as _c:
        _c.execute("SET LOCAL synchronous_commit = off")
        _c.execute("ALTER TABLE visits DISABLE TRIGGER trg_visits_patient_cache")
    with conn.cursor() as cur:
        if truncate:
            cur.execute("TRUNCATE lab_results, visits, patients, audit_logs, audit_log_archive, visit_backup RESTART IDENTITY")
        # patients
        with cur.copy("COPY patients (id, mrn, name, gender, birth_year, created_at, last_visit_id, last_visit_date) FROM STDIN") as cp:
            for row in gen_data.gen_patients(patients, seed_value):
                cp.write_row(tuple(row) + (None, None))
        # visits + visit_backup（同一行流写入两张表，保证快照逐字节一致）
        visit_pid = array("i", [0]) * (visits + 1)
        visit_year = array("i", [0]) * (visits + 1)
        with cur.copy("COPY visits (id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at) FROM STDIN") as cp_v:
            for row in gen_data.gen_visits(visits, patients, seed_value):
                cp_v.write_row(row)
                visit_pid[row[0]] = row[1]
                visit_year[row[0]] = row[2]
        # visit_backup = visits 的逐夜快照（同一事务内由已 COPY 的行派生，逐字节一致）
        cur.execute("INSERT INTO visit_backup (id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at) "
                    "SELECT id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at FROM visits")
        # lab_results
        with cur.copy("COPY lab_results (id, visit_id, patient_id, result_year, test_code, value_num, unit, flag, result_at) FROM STDIN") as cp:
            for row in gen_data.gen_labs(labs, visits, seed_value, visit_pid=visit_pid, visit_year=visit_year):
                cp.write_row(row)
        # audit_logs + audit_log_archive（同一行流，存档=链完好快照）
        with cur.copy("COPY audit_logs (id, actor, action, object_type, object_id, detail, created_at, chain_hash) FROM STDIN") as cp_a:
            for row in gen_data.gen_audit(patients, visits, seed_value):
                cp_a.write_row(row)
        # audit_log_archive = 事故前逐夜快照（干净审计链副本）
        cur.execute("INSERT INTO audit_log_archive (id, actor, action, object_type, object_id, detail, created_at, chain_hash) "
                    "SELECT id, actor, action, object_type, object_id, detail, created_at, chain_hash FROM audit_logs")
        # 回填患者最新就诊缓存（与触发器语义一致：按 visit_date DESC, id DESC 取最新）
        cur.execute("""
            UPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date
            FROM (SELECT DISTINCT ON (patient_id) patient_id, id, visit_date
                  FROM visits ORDER BY patient_id, visit_date DESC, id DESC) v
            WHERE v.patient_id = p.id
        """)
        cur.execute("UPDATE patients p SET last_visit_id = NULL, last_visit_date = NULL "
                    "WHERE NOT EXISTS (SELECT 1 FROM visits v WHERE v.patient_id = p.id)")
        cur.execute("SELECT setval(pg_get_serial_sequence('patients','id'), %s)", [patients])
        cur.execute("SELECT setval(pg_get_serial_sequence('visits','id'), %s)", [visits])
        cur.execute("SELECT setval(pg_get_serial_sequence('lab_results','id'), %s)", [labs])
        cur.execute("SELECT setval(pg_get_serial_sequence('audit_logs','id'), %s)", [patients + visits])
        cur.execute("SELECT setval(pg_get_serial_sequence('audit_log_archive','id'), %s)", [patients + visits])
    conn.commit()   # 先提交数据，清空待触发队列，下一事务再恢复触发器
    with conn.cursor() as _c:
        _c.execute("ALTER TABLE visits ENABLE TRIGGER trg_visits_patient_cache")
        for t in ("patients", "visits", "lab_results", "audit_logs", "audit_log_archive", "visit_backup"):
            _c.execute("ANALYZE %s" % t)
    conn.commit()
    conn.close()
    return round(time.time() - t0, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", choices=["small", "full"], default="full")
    ap.add_argument("--patients", type=int, default=None)
    ap.add_argument("--visits", type=int, default=None)
    ap.add_argument("--labs", type=int, default=None)
    ap.add_argument("--seed", type=int, default=gen_data.SEED)
    ap.add_argument("--no-truncate", action="store_true")
    args = ap.parse_args()
    if args.scale == "small":
        defaults = SCALE_SMALL
    else:
        defaults = SCALE_DEFAULT
    p = args.patients or defaults[0]
    v = args.visits or defaults[1]
    l = args.labs or defaults[2]
    secs = seed(p, v, l, args.seed, truncate=not args.no_truncate)
    print("seed: OK patients=%d visits=%d labs=%d audit=%d backup=%d secs=%.1f" % (p, v, l, p + v, v, secs))


if __name__ == "__main__":
    main()
