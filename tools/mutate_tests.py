#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mutation testing for #16962 (12 logic/contract mutants): each mutant is a single-point defect
applied to the reference workspace; the independent verifier is then run on a temp copy and the
mutant is KILLED iff at least one check fails AND the expected failure id is among the failures.
Usage:
    python tools/mutate_tests.py                # all 12 mutants (EMR_VERIFY_SCALE=small default)
    python tools/mutate_tests.py --only M01 M05
    python tools/mutate_tests.py --scale full   # slower, optional
Writes verifier/mutation-report.json and prints one line per mutant.
"""
from __future__ import annotations
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "solution" / "reference"
OUT = ROOT / "verifier" / "mutation-report.json"
SKIP = ("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".git", ".work", "media", "node_modules")

MUTANTS = [
    ("M01", "repairs/step02_bogus.sql", "不删事故坏行（bogus 行残留，约束重建失败）",
     [("DELETE FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021;", "SELECT 1;  -- M01: bogus rows kept")], "R04"),
    ("M02", "repairs/step03_year.sql", "不修 visit_year 错位（只尝试加约束）",
     [("UPDATE visits SET visit_year = EXTRACT(YEAR FROM visit_date)::int\nWHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int;",
       "SELECT 1;  -- M02: year mismatch kept")], "R04"),
    ("M03", "repairs/step04_dedup.sql", "不删重复检验（dup labs 残留）",
     [("DELETE FROM lab_results WHERE id >= 200000000;", "SELECT 1;  -- M03: duplicate labs kept")], "R02"),
    ("M04", "repairs/step05_orphans.sql", "不从 visit_backup 恢复孤儿就诊",
     [("UPDATE visits v SET patient_id = b.patient_id\nFROM visit_backup b\nWHERE v.id = b.id AND v.patient_id <> b.patient_id;",
       "SELECT 1;  -- M04: orphans kept")], "R03"),
    ("M05", "repairs/step06_seq.sql", "序列只设到 max(id)-1（下一次 nextval 仍会主键冲突）",
     [("SELECT setval('visits_id_seq', (SELECT max(id) FROM visits), true);",
       "SELECT setval('visits_id_seq', (SELECT max(id) - 1 FROM visits), true);")], "R11"),
    ("M06", "repairs/step07_index.sql", "索引列序错误（visit_date ASC 而非 DESC）",
     [("CREATE INDEX IF NOT EXISTS visits_patient_date_idx ON visits (patient_id, visit_date DESC);",
       "CREATE INDEX IF NOT EXISTS visits_patient_date_idx ON visits (patient_id, visit_date ASC);")], "R07"),
    ("M07", "repairs/step08_cache.sql", "重建触发器但不回填陈旧缓存",
     [("-- 回填全部患者缓存（与触发器语义一致的取最新规则）。\nUPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date\nFROM (SELECT DISTINCT ON (patient_id) patient_id, id, visit_date\n      FROM visits ORDER BY patient_id, visit_date DESC, id DESC) v\nWHERE v.patient_id = p.id;\nUPDATE patients p SET last_visit_id = NULL, last_visit_date = NULL\nWHERE NOT EXISTS (SELECT 1 FROM visits v WHERE v.patient_id = p.id);",
       "-- M07: cache backfill removed")], "R10"),
    ("M08", "repairs/step09_audit.sql", "恢复审计明细写错源（detail 未真正还原）",
     [("UPDATE audit_logs a SET detail = ar.detail\nFROM audit_log_archive ar\nWHERE a.id = ar.id AND a.detail <> ar.detail;",
       "UPDATE audit_logs a SET detail = a.detail\nFROM audit_log_archive ar\nWHERE a.id = ar.id AND a.detail <> ar.detail;")], "R13"),
    ("M09", "records/management/commands/repair_system.py", "跳过审计哈希链重算",
     [('        updates, _, head = rechain("repair")', '        updates, head = 0, None  # M09: no rechain')], "R13"),
    ("M10", "records/management/commands/repair_system.py", "--check 永远返回 0（诊断失职）",
     [("            sys.exit(0 if healthy else 1)\n        dbname = connection.settings_dict[\"NAME\"]",
       "            sys.exit(0)  # M10: check always exits 0\n        dbname = connection.settings_dict[\"NAME\"]")], "P06"),
    ("M11", "records/views.py", "患者摘要 latest_visit_id 恒为 null（读缓存契约破坏）",
     [('        "latest_visit_id": int(last_visit_id) if last_visit_id is not None else None,', '        "latest_visit_id": None,')], "A07"),
    ("M12", "records/views.py", "新建就诊 visit_year 硬编码 2025",
     [("        v = Visit.objects.create(patient_id=patient_id, visit_year=visit_date.year, visit_date=visit_date,",
       "        v = Visit.objects.create(patient_id=patient_id, visit_year=2025, visit_date=visit_date,")], "A08"),
]


def apply_mutant(ws: Path, rel: str, reps):
    p = ws / rel
    s = p.read_text(encoding="utf-8")
    orig = s
    for old, new in reps:
        if old not in s:
            raise RuntimeError("mutant pattern not found in " + rel + ": " + old[:70])
        s = s.replace(old, new)
    if s == orig:
        raise RuntimeError("mutant produced no change: " + rel)
    p.write_text(s, encoding="utf-8", newline="\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--scale", default="small")
    args = ap.parse_args()
    only = set(args.only or [])
    scale = args.scale
    prev = {}
    if OUT.is_file():
        try:
            prev = {m["id"]: m for m in json.loads(OUT.read_text(encoding="utf-8")).get("mutants", [])}
        except Exception:
            prev = {}
    entries = dict(prev)
    env = dict(os.environ)
    env.update({"PYTHONUTF8": "1", "EMR_VERIFY_SCALE": scale})
    for mid, rel, desc, reps, expect in MUTANTS:
        if only and mid not in only:
            continue
        t0 = time.time()
        tmp = tempfile.mkdtemp(prefix="emr_mut_")
        ws = os.path.join(tmp, "ws")
        shutil.copytree(str(REF), ws, ignore=shutil.ignore_patterns(*SKIP))
        try:
            apply_mutant(Path(ws), rel, reps)
            out = os.path.join(tmp, "report.json")
            r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "verifier" / "run_verifier.py"), "--target", ws, "--out", out],
                               env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
            rep = json.loads(Path(out).read_text(encoding="utf-8")) if os.path.isfile(out) else None
            if rep is None:
                failed_ids = ["NO_REPORT"]
            else:
                failed_ids = sorted(c["id"] for c in rep["checks"] if not c["ok"])
            killed = len(failed_ids) > 0 and (expect in failed_ids or "NO_REPORT" in failed_ids)
            entries[mid] = {"id": mid, "file": rel, "description": desc, "expected_fail": expect,
                            "killed": killed, "failed_ids": failed_ids, "failed_count": len(failed_ids), "secs": round(time.time() - t0, 1)}
            print(("[KILLED] " if killed else "[ALIVE ] ") + f"{mid} {desc} -> failed={failed_ids[:6]} ({entries[mid]['secs']}s)", flush=True)
        except Exception as e:
            entries[mid] = {"id": mid, "file": rel, "description": desc, "expected_fail": expect, "killed": False,
                            "failed_ids": [], "failed_count": 0, "error": str(e)[:200], "secs": round(time.time() - t0, 1)}
            print(f"[ERROR ] {mid} {desc}: {str(e)[:160]}", flush=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ordered = [entries[k] for k in sorted(entries)]
        killed_n = sum(1 for m in ordered if m.get("killed"))
        report = {"scale": scale, "total": len(ordered), "killed": killed_n, "alive": len(ordered) - killed_n,
                  "ok": len(ordered) == 12 and killed_n == 12, "note": "12 logic/contract mutants on reference; verifier run at EMR_VERIFY_SCALE=" + scale,
                  "mutants": ordered}
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    rep = json.loads(OUT.read_text(encoding="utf-8"))
    print(f"MUTATION killed={rep['killed']} alive={rep['alive']} (total={rep['total']}, scale={scale})")
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
