#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EMR #16962 事故复现器：在健康种子上注入「连环九故障」（对已注入的故障幂等跳过）。

故障清单（细节/症状/修复见 task/docs/INCIDENT.md）：
  f1_seq         visits_id_seq / lab_results_id_seq 被置回低位 → POST /api/visits 主键冲突 500
  f2_orphans     部分 visits.patient_id 被改写为不存在患者 → 详情 404、摘要计数缺失
  f3_dup_labs    部分 lab_results 被复制一份（id ≥ 2e8）→ 各计数翻倍
  f4_index       热点复合索引 visits_patient_date_idx 被删除 → 全表扫描
  f5_audit       audit_logs 行内容篡改 + 哈希链断裂
  f6_cache       visits 触发器/函数被删除 + 患者缓存切片被清 → 摘要 latest 过期
  f7_year        部分 visits.visit_year 错位(错减 1) → 年份过滤/汇总错乱
  f8_constraint  visits_visit_year_check 约束被删除 + 注入非法年份坏行
  f9_timeout     库级 statement_timeout 被钉到 60ms → 重查询 500

用法：
  EMR_DB_NAME=emr_dev python scripts/inject_faults.py            # 注入（逐项幂等）
  EMR_DB_NAME=emr_dev python scripts/inject_faults.py --report   # 仅报告当前故障标记
输出最后一行单行 JSON（markers 为各故障的量化标记）。
"""
import argparse
import json
import os
import sys

import psycopg

SEED_YEARS = (2021, 2026)
DUPL = 200000000          # 重复检验的 id 区间起点
BOGUS_BASE = 300000000    # 非法年份坏行 id 起点
BOGUS_N = 25
ORPHAN_BASE = 99000000    # 孤儿就诊虚假 patient_id 起点
ORPHAN_MOD = 877
DUP_MOD = 1913
TAMPER_MOD = 4000
CACHE_MOD = 611
YEAR_MOD = 523


def connect():
    dsn = "host=%s port=%s user=%s dbname=%s" % (
        os.environ.get("EMR_DB_HOST", "127.0.0.1"),
        os.environ.get("EMR_DB_PORT", "54329"),
        os.environ.get("EMR_DB_USER", "postgres"),
        os.environ.get("EMR_DB_NAME", "emr_dev"),
    )
    if os.environ.get("EMR_DB_PASSWORD"):
        dsn += " password=" + os.environ["EMR_DB_PASSWORD"]
    conn = psycopg.connect(dsn, autocommit=True)
    with conn.cursor() as cur:
        cur.execute("SET statement_timeout = 0")
    return conn


def q(conn, sql, args=None):
    with conn.cursor() as cur:
        cur.execute("SET statement_timeout = 0")
        cur.execute(sql, args or [])
        return cur.fetchone()[0]


def markers(conn):
    m = {}
    with conn.cursor() as cur:
        cur.execute("SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM visits_id_seq")
        row = cur.fetchone()
        m["seq_visits"] = int(row[0]) if row else 0
        cur.execute("SELECT max(id) FROM visits")
        m["max_visit_id"] = int(cur.fetchone()[0] or 0)
        m["orphans"] = int(q(conn, "SELECT count(*) FROM visits v WHERE NOT EXISTS (SELECT 1 FROM patients p WHERE p.id = v.patient_id)"))
        m["dup_labs"] = int(q(conn, "SELECT count(*) FROM lab_results r JOIN lab_results d ON d.visit_id = r.visit_id AND d.test_code = r.test_code AND d.result_at = r.result_at AND d.value_num = r.value_num AND d.unit = r.unit AND d.flag = r.flag AND d.id > r.id"))
        m["has_index"] = int(q(conn, "SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname='visits_patient_date_idx'"))
        m["audit_tampered"] = int(q(conn, "SELECT count(*) FROM audit_logs WHERE mod(id, %d) = 0 AND (detail <> 'REDACTED') IS FALSE" % TAMPER_MOD))
        m["audit_tamper_slice"] = int(q(conn, "SELECT count(*) FROM audit_logs WHERE mod(id, %d) = 0" % TAMPER_MOD))
        m["has_trigger"] = int(q(conn, "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_visits_patient_cache' AND NOT tgisinternal"))
        m["has_function"] = int(q(conn, "SELECT count(*) FROM pg_proc WHERE proname = 'fn_visits_patient_cache'"))
        m["stale_cache"] = int(q(conn, "SELECT count(*) FROM patients p WHERE mod(p.id, %d) = 0 AND p.last_visit_id IS NULL AND EXISTS (SELECT 1 FROM visits v WHERE v.patient_id = p.id)" % CACHE_MOD))
        m["year_mismatch"] = int(q(conn, "SELECT count(*) FROM visits WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int"))
        m["has_constraint"] = int(q(conn, "SELECT count(*) FROM pg_constraint WHERE conname = 'visits_visit_year_check'"))
        m["bogus_rows"] = int(q(conn, "SELECT count(*) FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021"))
        cur.execute("SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = current_database() AND s.setrole = 0")
        m["db_settings"] = int(cur.fetchone()[0])
        cur.execute("SELECT count(*) FROM visits")
        m["visits"] = int(cur.fetchone()[0])
        cur.execute("SELECT count(*) FROM lab_results")
        m["labs"] = int(cur.fetchone()[0])
    return m


def inject(conn):
    did = []
    with conn.cursor() as cur:
        cur.execute("SET statement_timeout = 0")
        # f1 序列倒退（按健康区间 max(id) 减半；异常批次的高位 id 不算在内）
        cur.execute("SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM visits_id_seq")
        _lv = cur.fetchone()[0]
        last = int(_lv) if _lv is not None else 0
        cur.execute("SELECT max(id) FROM visits WHERE id < %d" % DUPL)
        mx = int(cur.fetchone()[0] or 0)
        if mx > 0 and last >= mx:
            cur.execute("SELECT max(id) FROM lab_results WHERE id < %d" % DUPL)
            mx_labs = int(cur.fetchone()[0] or 0)
            cur.execute("SELECT setval('visits_id_seq', %s, false)", [max(1, mx // 2)])
            cur.execute("SELECT setval('lab_results_id_seq', %s, false)", [max(1, mx_labs // 2)])
            did.append("f1_seq")
        # f2 孤儿就诊
        cur.execute("SELECT count(*) FROM visits v WHERE NOT EXISTS (SELECT 1 FROM patients p WHERE p.id = v.patient_id)")
        if int(cur.fetchone()[0]) == 0:
            cur.execute("SET session_replication_role = replica")
            cur.execute(
                "UPDATE visits SET patient_id = %d + (mod(id, 50000)) WHERE mod(id, %d) = 0 "
                "AND EXISTS (SELECT 1 FROM lab_results l WHERE l.visit_id = visits.id)" % (ORPHAN_BASE, ORPHAN_MOD))
            cur.execute("SET session_replication_role = origin")
            did.append("f2_orphans")
        # f3 重复检验
        cur.execute("SELECT count(*) FROM lab_results WHERE id >= %d" % DUPL)
        if int(cur.fetchone()[0]) == 0:
            cur.execute(
                "INSERT INTO lab_results (id, visit_id, patient_id, result_year, test_code, value_num, unit, flag, result_at) "
                "SELECT %d + row_number() OVER (ORDER BY id), visit_id, patient_id, result_year, test_code, value_num, unit, flag, result_at "
                "FROM (SELECT * FROM lab_results WHERE mod(id, %d) = 0) t" % (DUPL, DUP_MOD))
            did.append("f3_dup_labs")
        # f4 索引被删
        cur.execute("SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname='visits_patient_date_idx'")
        if int(cur.fetchone()[0]) > 0:
            cur.execute("DROP INDEX IF EXISTS visits_patient_date_idx")
            did.append("f4_index")
        # f5 审计篡改（内容 + 链）
        cur.execute("SELECT count(*) FROM audit_logs WHERE mod(id, %d) = 0 AND detail = 'REDACTED'" % TAMPER_MOD)
        if int(cur.fetchone()[0]) == 0:
            cur.execute("UPDATE audit_logs SET detail = 'REDACTED', chain_hash = repeat('0', 64) WHERE mod(id, %d) = 0" % TAMPER_MOD)
            did.append("f5_audit")
        # f6 触发器删除 + 缓存切片清空
        cur.execute("SELECT count(*) FROM pg_proc WHERE proname = 'fn_visits_patient_cache'")
        if int(cur.fetchone()[0]) > 0:
            cur.execute("DROP TRIGGER IF EXISTS trg_visits_patient_cache ON visits")
            cur.execute("DROP FUNCTION IF EXISTS fn_visits_patient_cache()")
            cur.execute("UPDATE patients SET last_visit_id = NULL, last_visit_date = NULL WHERE mod(id, %d) = 0" % CACHE_MOD)
            did.append("f6_cache")
        # f8 约束删除（必须先于 f7：2021 年的错位行会落到 2020，违反 CHECK）
        cur.execute("SELECT count(*) FROM pg_constraint WHERE conname = 'visits_visit_year_check'")
        if int(cur.fetchone()[0]) > 0:
            cur.execute("ALTER TABLE visits DROP CONSTRAINT visits_visit_year_check")
            did.append("f8_constraint")
        # f7 年份错位
        cur.execute("SELECT count(*) FROM visits WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int")
        if int(cur.fetchone()[0]) == 0:
            cur.execute("UPDATE visits SET visit_year = visit_year - 1 WHERE mod(id, %d) = 0" % YEAR_MOD)
            did.append("f7_year")
        # f8 坏行（非法年份事故批次）
        cur.execute("SELECT count(*) FROM visits WHERE id >= %d" % BOGUS_BASE)
        if int(cur.fetchone()[0]) == 0:
            cur.execute("SELECT coalesce(max(id), 0) FROM patients")
            max_pid = int(cur.fetchone()[0] or 1)
            for k in range(BOGUS_N):
                year = 1899 + k
                vid = BOGUS_BASE + 1 + k
                pid = 1 + ((k * 997) % max_pid)
                cur.execute(
                    "INSERT INTO visits (id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, '2026-01-01 00:00:00')",
                    [vid, pid, year, "%04d-06-15" % year, "内科", "医生甲", "Z00.0", "incident-batch"])
            did.append("f8_bogus")
        # f9 库级超时
        cur.execute("SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = current_database() AND s.setrole = 0")
        if int(cur.fetchone()[0]) == 0:
            cur.execute("ALTER DATABASE %s SET statement_timeout TO '60ms'" % (os.environ.get("EMR_DB_NAME", "emr_dev"),))
            did.append("f9_timeout")
    return did


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    conn = connect()
    if args.report:
        print(json.dumps({"inject_report": True, "markers": markers(conn)}, ensure_ascii=False))
        return 0
    did = inject(conn)
    m = markers(conn)
    print("inject_faults: injected=%s" % ",".join(did) if did else "inject_faults: nothing-new (already broken)")
    print(json.dumps({"injected": did, "markers": m}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
