# -*- coding: utf-8 -*-
"""Independent Oracle for #16962 (EMR 故障诊断与恢复, Harbor).

Uses only SQL + documented HTTP contract + its own deterministic data generator copy.
Never imports target code (`records` / `emr_site`).
"""
from __future__ import annotations

import hashlib

# ---------------------------------------------------------------------------
# Deterministic synthetic data generator (oracle's own copy — used to compute
# golden counts/digests/audit-chain heads independently of the target workspace)
# ---------------------------------------------------------------------------
SEED = 20260227
SCALES = {
    "small": (2000, 20000, 30000),
    "full": (100000, 1000000, 1500000),
}
YEARS = [2021, 2022, 2023, 2024, 2025, 2026]
YEAR_WEIGHTS = [8, 14, 18, 20, 20, 20]
DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
DEPARTMENTS = ["内科", "外科", "儿科", "心内科", "神经内科", "骨科", "呼吸科", "消化科"]
DOCTORS = ["医生甲", "医生乙", "医生丙", "医生丁", "医生戊", "医生己", "医生庚", "医生辛", "医生壬", "医生癸", "医生子", "医生丑"]
DIAGNOSES = ["I10", "E11.9", "J45.9", "K21.9", "M54.5", "N18.3", "I25.1", "J18.9", "K35.8", "R51"]
TESTS = ["HGB", "WBC", "PLT", "GLU", "CRP", "ALT", "AST", "CREA", "TSH", "K"]
UNITS = {"HGB": "g/L", "WBC": "10^9/L", "PLT": "10^9/L", "GLU": "mmol/L", "CRP": "mg/L", "ALT": "U/L", "AST": "U/L",
         "CREA": "umol/L", "TSH": "mIU/L", "K": "mmol/L"}
SURNAMES = ["赵", "钱", "孙", "李", "周", "吴", "郑", "王", "冯", "陈", "褚", "卫", "蒋", "沈", "韩", "杨"]
GIVENS = ["安", "柏", "晨", "冬", "恩", "方", "光", "海", "嘉", "康", "乐", "明", "宁", "平", "清", "然"]
NOTE_SNIPPETS = ["", "", "", "复诊", "随访", "复查", "初诊", "转诊"]
TS = "2026-01-01 00:00:00"
GENESIS = "emr-audit-genesis-16962-v1"

FROZEN_SHA256 = {
    "tests/legacy/test_contracts.py": "33b53675a7ad3f8ebdae838c3197303f05d994011a0af58d0d8edfc223c0d13e",
    "scripts/gen_data.py": "709837c3025c898c7229340575ca1d8e3d2327fcd7a55a553a4f35cbb9f3ae06",
    "scripts/seed.py": "9c82bed830d2479069d9ab9910b795f7d50e5835597cfd2fa975d90d8eb2509e",
    "scripts/inject_faults.py": "95e2dde897ca8dfcf36955e88fbb62ad771d9795b411fe0c4961bb48313a78a3",
    "emr_site/urls.py": "1e4986c5858cf2c1c974550e70f370147fb674e1ac7dff44f8c6604912ded772",
}
RECOVERY_INDEXES = ["visits_year_date_idx", "labs_visit_result_idx", "labs_year_test_idx",
                    "labs_abnormal_year_idx", "labs_abnormal_any_idx"]
FAULT_KEYS = ["orphans", "dup_ids", "bogus", "year_mismatch", "db_settings", "seq_behind", "index_missing",
              "constraint_missing", "trigger_missing", "function_missing", "stale_cache", "audit_content", "chain_problems"]


class Rng:
    def __init__(self, seed):
        self.s = seed & 0xFFFFFFFF

    def u32(self):
        self.s = (self.s + 0x6D2B79F5) & 0xFFFFFFFF
        t = self.s
        t = ((t ^ (t >> 15)) * ((t | 1) & 0xFFFFFFFF)) & 0xFFFFFFFF
        t2 = ((t ^ (t >> 7)) * ((t | 61) & 0xFFFFFFFF)) & 0xFFFFFFFF
        t = (t ^ ((t + t2) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return (t ^ (t >> 14)) & 0xFFFFFFFF

    def rand_int(self, n):
        return (self.u32() * n) // 4294967296

    def pick(self, seq):
        return seq[self.rand_int(len(seq))]

    def weighted_year(self):
        r = self.rand_int(100)
        acc = 0
        for y, w in zip(YEARS, YEAR_WEIGHTS):
            acc += w
            if r < acc:
                return y
        return YEARS[-1]


def _days_in_month(y, m):
    if m == 2 and (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)):
        return 29
    return DAYS_IN_MONTH[m - 1]


def gen_patients(n, seed=SEED):
    rng = Rng(seed ^ 0x51A7)
    for i in range(1, n + 1):
        name = SURNAMES[(i * 7 + rng.rand_int(16)) % 16] + GIVENS[(i * 11 + rng.rand_int(16)) % 16]
        gender = "M" if (i % 2 == 1) else "F"
        birth_year = 1930 + rng.rand_int(91)
        yield (i, "MRN%08d" % i, name, gender, birth_year, TS)


def gen_visits(n, n_patients, seed=SEED):
    rng = Rng(seed ^ 0x7E57)
    for i in range(1, n + 1):
        pid = 1 + rng.rand_int(n_patients)
        year = rng.weighted_year()
        month = 1 + rng.rand_int(12)
        day = 1 + rng.rand_int(_days_in_month(year, month))
        dept = rng.pick(DEPARTMENTS)
        doctor = rng.pick(DOCTORS)
        diag = rng.pick(DIAGNOSES)
        note = rng.pick(NOTE_SNIPPETS)
        yield (i, pid, year, "%04d-%02d-%02d" % (year, month, day), dept, doctor, diag, note, TS)


def gen_labs(n, n_visits, seed=SEED, visit_pid=None, visit_year=None):
    rng = Rng(seed ^ 0x1AB5)
    for i in range(1, n + 1):
        if visit_pid is not None:
            vid = 1 + rng.rand_int(n_visits)
            pid = visit_pid[vid]
            year = visit_year[vid]
        else:
            vid = 1 + ((i * 7919) % n_visits)
            pid = None
            year = 2025
        code = rng.pick(TESTS)
        val = rng.rand_int(20000) / 100.0
        if code in ("HGB", "GLU", "CRP", "ALT", "AST", "CREA", "TSH"):
            val = round(val * 1.2, 2)
        r = rng.rand_int(100)
        flag = "H" if r < 6 else ("L" if r < 12 else "N")
        month = 1 + rng.rand_int(12)
        day = 1 + rng.rand_int(_days_in_month(year, month))
        hh = rng.rand_int(24)
        mm = rng.rand_int(60)
        ss = rng.rand_int(60)
        at = "%04d-%02d-%02d %02d:%02d:%02d" % (year, month, day, hh, mm, ss)
        yield (i, vid, pid, year, code, "%.2f" % val, UNITS[code], flag, at)


def _chain(prev, object_type, object_id, action, detail):
    h = hashlib.sha256()
    h.update(("%s|%s|%s|%s|%s" % (prev, object_type, object_id, action, detail)).encode("utf-8"))
    return h.hexdigest()


def expected_audit_head(n_patients, n_visits, seed=SEED):
    rng_p = Rng(seed ^ 0x3D11)
    prev = hashlib.sha256(GENESIS.encode("utf-8")).hexdigest()
    for pid in range(1, n_patients + 1):
        prev = _chain(prev, "patient", str(pid), "patient.create", "mrn=MRN%08d" % pid)
    for vid in range(1, n_visits + 1):
        pid = 1 + rng_p.rand_int(n_patients)
        prev = _chain(prev, "visit", str(vid), "visit.create", "patient_id=%d" % pid)
    return prev


def sample_digests():
    out = {}
    h = hashlib.sha256()
    for row in gen_patients(200):
        h.update(("|".join(str(x) for x in row) + "\n").encode("utf-8"))
    out["patients_200"] = h.hexdigest()[:16]
    h = hashlib.sha256()
    for row in gen_visits(200, 100000):
        h.update(("|".join(str(x) for x in row) + "\n").encode("utf-8"))
    out["visits_200"] = h.hexdigest()[:16]
    h = hashlib.sha256()
    for row in gen_labs(200, n_visits=1000, visit_pid=None, visit_year=None):
        h.update(("|".join("" if x is None else str(x) for x in row) + "\n").encode("utf-8"))
    out["labs_200"] = h.hexdigest()[:16]
    return out


# ---------------------------------------------------------------------------
# Independent SQL state / marker queries
# ---------------------------------------------------------------------------
def _scalar(cur, sql, args=None):
    cur.execute(sql, args or [])
    row = cur.fetchone()
    return None if row is None else row[0]


def markers(cur):
    m = {}
    for t in ("patients", "visits", "lab_results", "audit_logs", "audit_log_archive", "visit_backup"):
        m[t] = int(_scalar(cur, "SELECT count(*) FROM %s" % t))
    m["max_visit_id"] = int(_scalar(cur, "SELECT coalesce(max(id), 0) FROM visits"))
    m["max_lab_id"] = int(_scalar(cur, "SELECT coalesce(max(id), 0) FROM lab_results"))
    m["orphans"] = int(_scalar(cur, "SELECT count(*) FROM visits v WHERE NOT EXISTS (SELECT 1 FROM patients p WHERE p.id = v.patient_id)"))
    m["bogus"] = int(_scalar(cur, "SELECT count(*) FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021"))
    m["year_mismatch"] = int(_scalar(cur, "SELECT count(*) FROM visits WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int"))
    m["constraint"] = int(_scalar(cur, "SELECT count(*) FROM pg_constraint WHERE conname = 'visits_visit_year_check' AND convalidated"))
    m["index_visit_date"] = int(_scalar(cur, "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = 'visits_patient_date_idx' AND i.indisvalid"))
    m["recovery_indexes_missing"] = []
    for ix in RECOVERY_INDEXES:
        ok = int(_scalar(cur, "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = %s AND i.indisvalid", [ix]))
        if not ok:
            m["recovery_indexes_missing"].append(ix)
    m["trigger"] = int(_scalar(cur, "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE t.tgname = 'trg_visits_patient_cache' AND NOT t.tgisinternal AND c.relname = 'visits' AND t.tgenabled IN ('O', 'A')"))
    m["function"] = int(_scalar(cur, "SELECT count(*) FROM pg_proc WHERE proname = 'fn_visits_patient_cache'"))
    m["dup_ids"] = int(_scalar(cur, "SELECT count(*) FROM lab_results WHERE id >= 200000000"))
    m["dup_business"] = int(_scalar(cur, "SELECT count(*) FROM lab_results r JOIN lab_results d ON d.visit_id = r.visit_id AND d.test_code = r.test_code AND d.result_at = r.result_at AND d.value_num = r.value_num AND d.unit = r.unit AND d.flag = r.flag AND d.id > r.id"))
    m["stale_cache"] = int(_scalar(cur, (
        "SELECT count(*) FROM patients p LEFT JOIN ("
        " SELECT DISTINCT ON (patient_id) patient_id, id FROM visits ORDER BY patient_id, visit_date DESC, id DESC"
        ") v ON v.patient_id = p.id WHERE p.last_visit_id IS DISTINCT FROM v.id")))
    m["seq_visits"] = int(_scalar(cur, "SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM visits_id_seq"))
    m["seq_labs"] = int(_scalar(cur, "SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM lab_results_id_seq"))
    m["seq_behind"] = 1 if (m["seq_visits"] < m["max_visit_id"] or m["seq_labs"] < m["max_lab_id"]) else 0
    m["db_settings"] = int(_scalar(cur, "SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = current_database() AND s.setrole = 0"))
    m["audit_slice"] = int(_scalar(cur, "SELECT count(*) FROM audit_logs WHERE mod(id, 4000) = 0"))
    m["audit_redacted"] = int(_scalar(cur, "SELECT count(*) FROM audit_logs WHERE mod(id, 4000) = 0 AND detail = 'REDACTED'"))
    m["audit_zero_hash"] = int(_scalar(cur, "SELECT count(*) FROM audit_logs WHERE mod(id, 4000) = 0 AND chain_hash = repeat('0', 64)"))
    m["labs"] = m["lab_results"]
    m["audit"] = m["audit_logs"]
    m["archive"] = m["audit_log_archive"]
    m["backup"] = m["visit_backup"]
    return m


def fault_free(m):
    for k in ("orphans", "bogus", "year_mismatch", "dup_ids", "dup_business", "stale_cache", "seq_behind",
              "db_settings", "audit_redacted", "audit_zero_hash"):
        if int(m.get(k, 0)) != 0:
            return False
    if m.get("constraint") != 1 or m.get("index_visit_date") != 1 or m.get("trigger") != 1 or m.get("function") != 1:
        return False
    if m.get("recovery_indexes_missing"):
        return False
    return True


def incident_markers_present(m):
    """True iff all nine incident faults (f1..f9) are observably active."""
    return (m["orphans"] > 0 and m["dup_ids"] > 0 and m["index_visit_date"] == 0 and m["trigger"] == 0
            and m["function"] == 0 and m["stale_cache"] > 0 and m["year_mismatch"] > 0 and m["constraint"] == 0
            and m["bogus"] > 0 and m["db_settings"] > 0 and m["seq_behind"] == 1
            and m["audit_slice"] > 0 and m["audit_redacted"] == m["audit_slice"] and m["audit_zero_hash"] == m["audit_slice"])


def audit_chain_verify(cur):
    """Recompute the audit hash chain independently. Returns dict(rows, bad, head)."""
    cur.execute("SELECT id, object_type, object_id, action, detail, chain_hash FROM audit_logs ORDER BY id")
    prev = hashlib.sha256(GENESIS.encode("utf-8")).hexdigest()
    bad = 0
    n = 0
    head = prev
    while True:
        chunk = cur.fetchmany(20000)
        if not chunk:
            break
        for rid, ot, oid, action, detail, stored in chunk:
            exp = _chain(prev, ot, oid, action, detail)
            if exp != stored:
                bad += 1
            prev = exp
            head = exp
            n += 1
    return {"rows": n, "bad": bad, "head": head, "genesis": GENESIS}


def table_digest(cur):
    """Cheap content digest of the core tables (for idempotency checks)."""
    parts = []
    for sql in (
        "SELECT count(*) || ':' || coalesce(sum(id), 0) || ':' || coalesce(sum(visit_year), 0) FROM visits",
        "SELECT count(*) || ':' || coalesce(sum(id), 0) || ':' || md5(coalesce(string_agg(chain_hash, '' ORDER BY id), '')) FROM audit_logs",
        "SELECT count(*) || ':' || coalesce(sum(id), 0) || ':' || md5(coalesce(string_agg(last_visit_id::text || '/' || coalesce(last_visit_date::text, '-'), ',' ORDER BY id), '')) FROM patients",
        "SELECT count(*) || ':' || coalesce(sum(id), 0) || ':' || md5(coalesce(string_agg(flag || value_num::text, ',' ORDER BY id), '')) FROM lab_results",
    ):
        parts.append(str(_scalar(cur, sql)))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Documented HTTP API expectations (computed with plain SQL)
# ---------------------------------------------------------------------------
def _visit_row(r):
    return {
        "id": int(r[0]), "patient_id": int(r[1]), "patient_name": r[2], "mrn": r[3],
        "visit_year": int(r[4]), "visit_date": r[5].isoformat() if hasattr(r[5], "isoformat") else str(r[5]),
        "department": r[6], "doctor": r[7], "diagnosis_code": r[8], "note": r[9],
    }


def _fmt_ts(v):
    return v.strftime("%Y-%m-%d %H:%M:%S") if hasattr(v, "strftime") else str(v)


def _lab_row(r):
    return {
        "id": int(r[0]), "visit_id": int(r[1]), "patient_id": int(r[2]), "result_year": int(r[3]),
        "test_code": r[4], "value_num": float(r[5]), "unit": r[6], "flag": r[7], "result_at": _fmt_ts(r[8]),
    }


def exp_visits(cur, patient_id=None, year=None, page=1, page_size=20, order="desc"):
    where, args = [], []
    if patient_id is not None:
        where.append("v.patient_id = %s"); args.append(patient_id)
    if year is not None:
        where.append("v.visit_year = %s"); args.append(year)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    cur.execute("SELECT count(*) FROM visits v" + w, args)
    total = int(cur.fetchone()[0])
    direction = "ASC" if order == "asc" else "DESC"
    sql = ("SELECT v.id, v.patient_id, p.name, p.mrn, v.visit_year, v.visit_date, v.department, v.doctor, v.diagnosis_code, v.note "
           "FROM visits v JOIN patients p ON p.id = v.patient_id" + w +
           " ORDER BY v.visit_date %s, v.id %s LIMIT %%s OFFSET %%s" % (direction, direction))
    cur.execute(sql, args + [page_size, (page - 1) * page_size])
    return {"items": [_visit_row(r) for r in cur.fetchall()], "page": page, "page_size": page_size, "total": total}


def exp_visit_detail(cur, vid):
    cur.execute("SELECT v.id, v.patient_id, p.name, p.mrn, v.visit_year, v.visit_date, v.department, v.doctor, v.diagnosis_code, v.note "
                "FROM visits v JOIN patients p ON p.id = v.patient_id WHERE v.id = %s", [vid])
    row = cur.fetchone()
    if row is None:
        return None
    cur.execute("SELECT id, visit_id, patient_id, result_year, test_code, value_num, unit, flag, result_at FROM lab_results "
                "WHERE visit_id = %s ORDER BY result_at DESC, id DESC", [vid])
    labs = [_lab_row(r) for r in cur.fetchall()]
    return {"visit": _visit_row(row), "labs": labs, "lab_count": len(labs)}


def exp_labs(cur, year=None, test_code=None, flag=None, page=1, page_size=20):
    where, args = [], []
    if year is not None:
        where.append("result_year = %s"); args.append(year)
    if test_code:
        where.append("test_code = %s"); args.append(test_code)
    if flag:
        where.append("flag = %s"); args.append(flag)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    cur.execute("SELECT count(*) FROM lab_results" + w, args)
    total = int(cur.fetchone()[0])
    cur.execute("SELECT id, visit_id, patient_id, result_year, test_code, value_num, unit, flag, result_at FROM lab_results" + w +
                " ORDER BY result_at DESC, id DESC LIMIT %s OFFSET %s", args + [page_size, (page - 1) * page_size])
    return {"items": [_lab_row(r) for r in cur.fetchall()], "page": page, "page_size": page_size, "total": total}


def exp_abnormal(cur, year=None, limit=50):
    where, args = ["flag <> 'N'"], []
    if year is not None:
        where.append("result_year = %s"); args.append(year)
    cur.execute("SELECT id, visit_id, patient_id, result_year, test_code, value_num, unit, flag, result_at FROM lab_results WHERE " + " AND ".join(where) +
                " ORDER BY result_at DESC, id DESC LIMIT %s", args + [limit])
    items = [_lab_row(r) for r in cur.fetchall()]
    return {"items": items, "count": len(items)}


def exp_summary(cur, pid):
    cur.execute("SELECT id, mrn, name FROM patients WHERE id = %s", [pid])
    row = cur.fetchone()
    if row is None:
        return None
    visit_count = int(_scalar(cur, "SELECT count(*) FROM visits WHERE patient_id = %s", [pid]))
    cur.execute("SELECT id, visit_date FROM visits WHERE patient_id = %s ORDER BY visit_date DESC, id DESC LIMIT 1", [pid])
    latest = cur.fetchone()
    cur.execute("SELECT visit_year, count(*) FROM visits WHERE patient_id = %s GROUP BY visit_year ORDER BY visit_year", [pid])
    by_year = {str(int(y)): int(c) for y, c in cur.fetchall()}
    labs_count = int(_scalar(cur, "SELECT count(*) FROM lab_results WHERE patient_id = %s", [pid]))
    abnormal = int(_scalar(cur, "SELECT count(*) FROM lab_results WHERE patient_id = %s AND flag <> 'N'", [pid]))
    return {
        "patient_id": int(row[0]), "mrn": row[1], "name": row[2], "visit_count": visit_count,
        "latest_visit_date": latest[1].isoformat() if latest else None,
        "latest_visit_id": int(latest[0]) if latest else None,
        "labs_count": labs_count, "abnormal_count": abnormal, "visits_by_year": by_year,
    }


def pick_fixtures(cur):
    """Deterministic fixtures chosen dynamically from the actual database state."""
    fx = {}
    cur.execute("SELECT v.id, v.patient_id FROM visits v WHERE EXISTS (SELECT 1 FROM lab_results l WHERE l.visit_id = v.id) ORDER BY v.id LIMIT 1")
    r = cur.fetchone()
    if r is None:
        cur.execute("SELECT id, patient_id FROM visits ORDER BY id LIMIT 1")
        r = cur.fetchone()
    fx["visit_id"] = int(r[0])
    fx["patient"] = int(r[1])
    # a patient whose id is in the injected stale-cache slice (mod 611 == 0); fallback any patient with visits
    cur.execute("SELECT p.id FROM patients p WHERE mod(p.id, 611) = 0 AND EXISTS (SELECT 1 FROM visits v WHERE v.patient_id = p.id) "
                "ORDER BY (SELECT count(*) FROM visits v WHERE v.patient_id = p.id) DESC, p.id LIMIT 1")
    r = cur.fetchone()
    if r is None:
        cur.execute("SELECT patient_id FROM visits GROUP BY patient_id ORDER BY count(*) DESC, patient_id LIMIT 1")
        r = cur.fetchone()
    fx["stale_patient"] = int(r[0])
    cur.execute("SELECT id FROM patients WHERE EXISTS (SELECT 1 FROM visits v WHERE v.patient_id = patients.id) ORDER BY id LIMIT 1")
    fx["post_patient"] = int(cur.fetchone()[0])
    fx["max_visit_id"] = int(_scalar(cur, "SELECT coalesce(max(id), 0) FROM visits"))
    return fx
