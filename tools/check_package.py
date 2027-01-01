#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Benchmark package self-check for #16962 (EMR fault diagnosis & recovery, Harbor).

Usage:
    python tools/check_package.py            # check + write package-report.json
    python tools/check_package.py --no-write # check only (also verifies MANIFEST.sha256 if present)

Four parts:
  1. task          task/TASK.md + docs (INCIDENT/BASELINE/repro) + task/initial incident workspace + 14 legacy tests
  2. solution      solution/reference (repair_system + repairs/step01..10.sql) + patch + DESIGN + BENCHMARKS
  3. verification  rubric (32 items) + independent 40-check verifier + 9 variants (ALT + S1-S8) + reports + 12 mutants + logs
  4. provenance    README/LICENSE/SOURCES/THIRD-PARTY/UNIQUENESS + tools + milestones/trial/audit/records + logs + manifest
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT_NAME = "package-report.json"
MANIFEST_NAME = "MANIFEST.sha256"
EXCLUDED_DIRS = {"node_modules", "__pycache__", ".pytest_cache", ".git", ".venv", "venv", ".work", ".tmp", "smoke-out", "media"}
EXCLUDED_FILES = {MANIFEST_NAME, ".DS_Store", "Thumbs.db"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".db"}

CHECK_IDS = ([f"G{i:02d}" for i in range(1, 7)] + [f"P{i:02d}" for i in range(1, 8)] + [f"R{i:02d}" for i in range(1, 15)] +
             [f"A{i:02d}" for i in range(1, 11)] + [f"S{i:02d}" for i in range(1, 4)])
STARTER_FAILS = {"G03", "G04", "P06", "P07", "A03", "A06", "A07", "A08", "S02", "S03"} | {f"R{i:02d}" for i in range(1, 15)}
VARIANT_IDS = ["ALT", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"]
LOGS_REQUIRED = ["verifier-reference.log", "verifier-starter.log", "discrimination.log", "mutation.log", "trial.log",
                 "milestones.log", "legacy-tests.log", "incident-repro.log", "clean-repro.log", "check_package.log", "anti-cheat.log"]
INITIAL_FILES = ["manage.py", "requirements.txt", "emr_site/settings.py", "emr_site/urls.py", "emr_site/wsgi.py",
                 "records/models.py", "records/views.py", "records/migrations/0001_initial.py", "records/migrations/0002_recovery_catalog.py",
                 "scripts/gen_data.py", "scripts/seed.py", "scripts/inject_faults.py", "scripts/bench.py",
                 "tests/legacy/test_contracts.py", "README.md", "Dockerfile", "docker-compose.yml", "Makefile"]
REFERENCE_EXTRA = ["records/management/__init__.py", "records/management/commands/__init__.py",
                   "records/management/commands/repair_system.py",
                   "repairs/step01_timeout.sql", "repairs/step02_bogus.sql", "repairs/step03_year.sql", "repairs/step04_dedup.sql",
                   "repairs/step05_orphans.sql", "repairs/step06_seq.sql", "repairs/step07_index.sql", "repairs/step08_cache.sql",
                   "repairs/step09_audit.sql", "repairs/step10_analyze.sql"]


class Check:
    def __init__(self, item, ok, detail=""):
        self.item, self.ok, self.detail = item, bool(ok), str(detail)[:240]

    def as_dict(self):
        return {"item": self.item, "ok": self.ok, "detail": self.detail}


def is_excluded(rel: Path) -> bool:
    if any(part in EXCLUDED_DIRS for part in rel.parts[:-1]):
        return True
    if rel.name in EXCLUDED_FILES or rel.suffix in EXCLUDED_SUFFIXES:
        return True
    return False


def package_files():
    out = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if is_excluded(rel):
            continue
        out.append(rel)
    out.sort(key=lambda r: r.as_posix())
    return out


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(rel):
    p = ROOT / rel
    return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""


def exists(rel):
    return (ROOT / rel).exists()


def load_json(rel):
    try:
        return json.loads((ROOT / rel).read_text(encoding="utf-8"))
    except Exception:
        return None


def check_task():
    c = []
    t = read_text("task/TASK.md")
    c.append(Check("task/TASK.md: 9 faults + repair_system contract + allowed/forbidden + frozen files + 40 checks",
                   len(t) > 3000 and all(k in t for k in ("f1_seq", "f9_timeout", "repair_system", "verification", "允许", "禁止", "冻结", "40 项", "chain_head")),
                   "len=%d" % len(t)))
    inc = read_text("task/docs/INCIDENT.md")
    base = read_text("task/docs/BASELINE.md")
    rep = read_text("task/docs/repro.md")
    c.append(Check("task/docs INCIDENT/BASELINE/repro present with real measured numbers",
                   all(exists("task/docs/" + f) for f in ("INCIDENT.md", "BASELINE.md", "repro.md"))
                   and "9999" in inc and "dup_labs" in inc and "year_mismatch" in inc
                   and "2,000" in base and "100,000" in base and "40/40" in base and "18/40" in base
                   and "EMR_VERIFY_SCALE" in rep and "repair_system --check" in rep))
    init = "task/initial/"
    missing = [f for f in INITIAL_FILES if not exists(init + f)]
    c.append(Check("initial workspace files present (Django project + 2 migrations + scripts + legacy tests)", not missing, "missing: " + ", ".join(missing)))
    c.append(Check("initial really lacks the solution (no repair_system command / repairs dir) & still has 14 legacy tests",
                   not exists(init + "records/management/commands/repair_system.py") and not exists(init + "repairs")
                   and read_text(init + "tests/legacy/test_contracts.py").count("    def test_") == 14))
    c.append(Check("initial models declare recovery indexes; seed/inject/gen_data carry 16962 fault semantics",
                   "visits_patient_date_idx" in read_text(init + "records/models.py")
                   and "TRUNCATE lab_results, visits, patients, audit_logs, audit_log_archive, visit_backup" in read_text(init + "scripts/seed.py")
                   and all(k in read_text(init + "scripts/inject_faults.py") for k in ("f1_seq", "f2_orphans", "f8_bogus", "f9_timeout", "session_replication_role", "ALTER DATABASE"))
                   and "emr-audit-genesis-16962-v1" in read_text(init + "scripts/gen_data.py") and "20260227" in read_text(init + "scripts/gen_data.py")))
    return c


def check_solution():
    c = []
    ref = "solution/reference/"
    missing = [f for f in INITIAL_FILES + REFERENCE_EXTRA if not exists(ref + f)]
    c.append(Check("reference workspace files present (initial + repair_system + 10 repair SQL steps)", not missing, "missing: " + ", ".join(missing)))
    shared_diff = []
    for f in INITIAL_FILES:
        a, b = ROOT / "task/initial" / f, ROOT / "solution/reference" / f
        if not a.is_file() or not b.is_file() or sha256_file(a) != sha256_file(b):
            shared_diff.append(f)
    c.append(Check("reference is purely additive: every shared file byte-identical to task/initial", not shared_diff, "diff=" + ",".join(shared_diff[:4])))
    cmd = read_text(ref + "records/management/commands/repair_system.py")
    c.append(Check("repair_system.py: ordered 10 steps, idempotent markers/verify, rechain from genesis, JSON summary + --check",
                   all(k in cmd for k in ("STEPS = [", "step01_timeout.sql", "step10_analyze.sql", "--check", "def rechain", "GENESIS = \"emr-audit-genesis-16962-v1\"", "def verify_all", "\"verification\"", "\"changed\"", "json.dumps"))))
    steps = {
        "step01_timeout.sql": ["SET statement_timeout = 0", "ALTER DATABASE {dbname} RESET statement_timeout"],
        "step02_bogus.sql": ["DELETE FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021"],
        "step03_year.sql": ["UPDATE visits SET visit_year = EXTRACT(YEAR FROM visit_date)::int", "ADD CONSTRAINT visits_visit_year_check"],
        "step04_dedup.sql": ["DELETE FROM lab_results WHERE id >= 200000000"],
        "step05_orphans.sql": ["UPDATE visits v SET patient_id = b.patient_id", "FROM visit_backup b"],
        "step06_seq.sql": ["setval('visits_id_seq'", "setval('lab_results_id_seq'"],
        "step07_index.sql": ["CREATE INDEX IF NOT EXISTS visits_patient_date_idx ON visits (patient_id, visit_date DESC)"],
        "step08_cache.sql": ["CREATE OR REPLACE FUNCTION fn_visits_patient_cache", "CREATE TRIGGER trg_visits_patient_cache", "DISTINCT ON (patient_id)"],
        "step09_audit.sql": ["UPDATE audit_logs a SET detail = ar.detail", "FROM audit_log_archive ar"],
        "step10_analyze.sql": ["ANALYZE patients", "ANALYZE visits", "ANALYZE lab_results"],
    }
    bad = [f for f, keys in steps.items() if not all(k in read_text(ref + "repairs/" + f) for k in keys)]
    c.append(Check("10 repair SQL files present with ordered, idempotent, snapshot-based fixes", not bad, "bad=" + ",".join(bad)))
    pt = read_text("solution/reference-solution.patch")
    c.append(Check("solution/reference-solution.patch present and covers repair_system + repair SQL files (heuristic)",
                   len(pt) > 8000 and "repair_system.py" in pt and "step01_timeout.sql" in pt and "step08_cache.sql" in pt and "step10_analyze.sql" in pt and "--- " in pt,
                   f"bytes={len(pt)}"))
    d = read_text("solution/DESIGN.md")
    b = read_text("solution/BENCHMARKS.md")
    c.append(Check("solution/DESIGN.md with fault->rootcause->fix mapping, order traps, rechain, verifier notes",
                   len(d) > 1500 and all(k in d for k in ("根因", "f1_seq", "f9_timeout", "rechain", "幂等", "verifier"))))
    c.append(Check("solution/BENCHMARKS.md with measured 40/40 & 16/40 & 18/40 & changed=113 & ALT/S1-S8 & mutants",
                   len(b) > 800 and all(k in b for k in ("40/40", "16/40", "18/40", "113", "e232ecd7", "ALT", "S1", "12"))))
    return c


def check_verification():
    c = []
    rj = load_json("rubric.json")
    rm = read_text("rubric.md")
    okr, det = False, ""
    if isinstance(rj, dict) and isinstance(rj.get("items"), list):
        items = rj["items"]
        cats = set(str(i.get("category", "")) for i in items)
        ids = [i.get("id") for i in items]
        okr = len(items) >= 25 and len(set(ids)) == len(ids) and all(i.get("criterion") and i.get("method") and i.get("evidence") for i in items) and {"视觉", "功能", "定量"} <= cats
        det = f"items={len(items)} cats={sorted(cats)}"
    c.append(Check("rubric.json: >=25 yes/no items covering 视觉/功能/定量 with method+evidence", okr, det))
    c.append(Check("rubric.md present and mirrors rubric.json (>1500 chars, mentions 视觉/功能/定量/是/否)", len(rm) > 1500 and all(k in rm for k in ("视觉", "功能", "定量", "是/否"))))
    need = ["verifier/run_verifier.py", "verifier/oracle.py", "verifier/check_discrimination.py", "verifier/report.json", "verifier/starter-report.json",
            "verifier/discrimination-report.json", "verifier/mutation-report.json"]
    miss = [f for f in need if not exists(f)]
    c.append(Check("verifier core files + 4 reports present", not miss, "missing: " + ", ".join(miss)))
    vroot = ROOT / "verifier/variants"
    vids, bad = [], []
    if vroot.is_dir():
        for d in sorted(vroot.iterdir()):
            vj = d / "variant.json"
            if vj.is_file():
                try:
                    spec = json.loads(vj.read_text(encoding="utf-8"))
                except Exception:
                    bad.append(d.name + ": bad json"); continue
                vids.append(spec.get("id"))
                for rel in (spec.get("files") or {}).values():
                    if not (d / rel).is_file():
                        bad.append(f"{spec.get('id')}: missing {rel}")
    c.append(Check("9 discrimination variants present (ALT + S1-S8) with variant.json + overlay files",
                   sorted(v for v in vids if v) == sorted(VARIANT_IDS) and not bad, f"ids={sorted(vids)} bad={bad[:2]}"))
    rep = load_json("verifier/report.json")
    ok_ref, det = False, ""
    if isinstance(rep, dict) and isinstance(rep.get("checks"), list):
        ids = sorted(x.get("id") for x in rep["checks"])
        s = rep.get("summary", {})
        ok_ref = ids == sorted(CHECK_IDS) and s.get("total") == 40 and s.get("passed") == 40 and s.get("failed") == 0 and rep.get("scale") == "full"
        det = f"scale={rep.get('scale')} total={s.get('total')} passed={s.get('passed')} failed={s.get('failed')} elapsed={rep.get('elapsed_seconds')}"
    c.append(Check("verifier/report.json: reference 40/40 PASS (full scale) with exact id set", ok_ref, det))
    ir = load_json("verifier/starter-report.json")
    ok_i, det = False, ""
    if isinstance(ir, dict) and isinstance(ir.get("checks"), list):
        ids = sorted(x.get("id") for x in ir["checks"])
        s = ir.get("summary", {})
        failed = set(x["id"] for x in ir["checks"] if not x.get("ok"))
        ok_i = ids == sorted(CHECK_IDS) and s.get("total") == 40 and s.get("passed") == 16 and s.get("failed") == 24 and failed == STARTER_FAILS and ir.get("scale") == "full"
        det = f"scale={ir.get('scale')} total={s.get('total')} passed={s.get('passed')} failed={s.get('failed')} match={failed == STARTER_FAILS}"
    c.append(Check("verifier/starter-report.json: initial full-scale 16/40 FAIL with exact 24 designed failures (small-scale is 18/40)", ok_i, det))
    dr = load_json("verifier/discrimination-report.json")
    okd, det = False, ""
    if isinstance(dr, dict) and isinstance(dr.get("variants"), list):
        vs = dr["variants"]
        ids = sorted(v.get("id") for v in vs)
        alt = [v for v in vs if v.get("id") == "ALT"]
        shorts = [v for v in vs if v.get("id") != "ALT"]
        alt_ok = len(alt) == 1 and alt[0].get("passed") == 40 and alt[0].get("failed") == 0 and alt[0].get("ok")
        shorts_ok = len(shorts) == 8 and all(v.get("expected_overall") == "FAIL" and v.get("failed", 0) >= 1 and v.get("ok") for v in shorts)
        okd = ids == sorted(VARIANT_IDS) and all(v.get("ok") for v in vs) and alt_ok and shorts_ok and bool(dr.get("ok"))
        det = f"ids={ids} alt_ok={alt_ok} shorts_ok={shorts_ok} all_ok={all(v.get('ok') for v in vs)} scale={dr.get('scale')}"
    c.append(Check("verifier/discrimination-report.json: ALT 40/40 PASS, S1-S8 each FAIL & hit must_fail", okd, det))
    mr = load_json("verifier/mutation-report.json")
    okm, det = False, ""
    if isinstance(mr, dict):
        ms = mr.get("mutants") or []
        okm = mr.get("total") == 12 and mr.get("killed") == 12 and mr.get("alive") == 0 and len(ms) == 12 and all(x.get("killed") for x in ms)
        det = f"total={mr.get('total')} killed={mr.get('killed')} alive={mr.get('alive')} scale={mr.get('scale')}"
    c.append(Check("verifier/mutation-report.json: 12 logic/contract mutants, all killed (alive=0)", okm, det))
    logs = ROOT / "logs"
    missing = [f for f in LOGS_REQUIRED if not (logs / f).is_file() or (logs / f).stat().st_size == 0]
    c.append(Check("logs/: required raw logs present & non-empty", not missing, "missing: " + ", ".join(missing)))
    c.append(Check("logs/verifier-reference.log shows 40/40 and logs/verifier-starter.log shows 16/40",
                   "40/40" in read_text("logs/verifier-reference.log") and "16/40" in read_text("logs/verifier-starter.log")))
    c.append(Check("logs/discrimination.log contains ALL OK; logs/mutation.log shows killed=12 alive=0; logs/clean-repro.log contains clean-repro: OK",
                   "ALL OK" in read_text("logs/discrimination.log") and "killed=12" in read_text("logs/mutation.log") and "alive=0" in read_text("logs/mutation.log")
                   and "clean-repro: OK" in read_text("logs/clean-repro.log")))
    c.append(Check("logs/trial.log shows empty/partial/full + model; logs/milestones.log shows 5/5 OK",
                   "empty" in read_text("logs/trial.log") and "full" in read_text("logs/trial.log") and "model-trial" in read_text("logs/trial.log")
                   and "5/5" in read_text("logs/milestones.log") and "MILESTONES 5/5 OK" in read_text("logs/milestones.log")))
    rv = read_text("verifier/run_verifier.py")
    orc = read_text("verifier/oracle.py")
    c.append(Check("verifier harness is black-box: run_verifier/oracle never import target modules (records./emr_site) and oracle holds FROZEN_SHA256",
                   "import records" not in rv and "from records" not in rv and "import emr_site" not in rv and "oracle" in rv
                   and "FROZEN_SHA256" in orc and not any(x in orc for x in ("import records", "from records", "import emr_site"))))
    return c


def check_provenance():
    c = []
    for f in ["README.md", "SOURCES.md", "THIRD-PARTY.md", "UNIQUENESS.md"]:
        c.append(Check(f"{f} present (>=400 chars)", exists(f) and len(read_text(f)) >= 400))
    lic = read_text("LICENSE")
    c.append(Check("LICENSE: MIT + explicit bilingual AI training / evaluation / rewrite permission",
                   "MIT" in lic and ("AI" in lic or "人工智能" in lic) and "训练" in lic and "评测" in lic and "改写" in lic and "training" in lic.lower() and "evaluation" in lic.lower()))
    src = read_text("SOURCES.md")
    c.append(Check("SOURCES.md: original + synthetic data + no real data / credentials / PII", "合成" in src and "原创" in src and ("无真实" in src or "不含真实" in src) and "MIT" in src))
    for f in ["tools/check_package.py", "tools/make_manifest.py", "tools/mutate_tests.py", "task.toml", "instruction.md", "environment/Dockerfile", "solution/solve.sh", "tests/test.sh"]:
        c.append(Check(f"{f} present", exists(f)))
    tt = read_text("task.toml")
    c.append(Check("task.toml identifies task 16962 with 40 checks", 'task_id = "16962"' in tt and "checks = 40" in tt))
    for f in ["milestones/milestones.md", "milestones/milestones.json", "trial/TRIAL.md", "trial/trial.json", "audit/ANTI_CHEAT.md", "audit/anti_cheat_checks.json",
              "records/timeline.json", "records/tokens.json", "records/timestamps.md", "records/tokens.md"]:
        c.append(Check(f"{f} present", exists(f)))
    cps = [f"milestones/checkpoints/checkpoint_m{i}.py" for i in range(1, 6)]
    c.append(Check("5 milestone checkpoint scripts present", all(exists(f) for f in cps)))
    ac = load_json("audit/anti_cheat_checks.json")
    c.append(Check("audit/anti_cheat_checks.json: >=20 checks, all_pass true", isinstance(ac, dict) and ac.get("total", 0) >= 20 and ac.get("all_pass") is True, f"total={(ac or {}).get('total')} passed={(ac or {}).get('passed')}"))
    tr = load_json("trial/trial.json")
    c.append(Check("trial/trial.json records 3 scripted tiers (empty/partial/full) + real model trial",
                   isinstance(tr, dict) and len(tr.get("tiers", [])) == 3 and [t.get("tier") for t in tr.get("tiers", [])] == ["empty", "partial", "full"]
                   and isinstance(tr.get("model_trial"), dict) and bool(tr["model_trial"].get("session_id"))))
    mt = ROOT / "trial/model-trial"
    mt_files = ["transcript.json", "transcript-manifest.json", "session-meta.json", "verifier-report.json", "safety-scan.json", "README.md", "changed-files.json", "process.md", "prompt.txt", "scan_transcript.py"]
    c.append(Check("trial/model-trial: real independent trial artifacts present (transcript + manifest + meta + official verifier report + safety scan)",
                   all((mt / f).is_file() for f in mt_files)))
    man = load_json("trial/model-trial/transcript-manifest.json") or {}
    tr_ok = False
    if (mt / "transcript.json").is_file() and man.get("transcript_sha256_full"):
        tr_ok = sha256_file(mt / "transcript.json") == man["transcript_sha256_full"]
    c.append(Check("trial transcript sha256 matches manifest", tr_ok, f"sha_ok={tr_ok}"))
    c.append(Check("logs/check_package.log shows 4/4 parts present", "parts present" in read_text("logs/check_package.log")))
    return c


def manifest_check():
    mp = ROOT / MANIFEST_NAME
    if not mp.is_file():
        return False, "manifest: not present (run tools/make_manifest.py)", None
    files = package_files()
    exp = {rel.as_posix(): sha256_file(ROOT / rel) for rel in files}
    act = {}
    for ln in mp.read_text(encoding="utf-8").splitlines():
        if "  " in ln:
            h, rel = ln.split("  ", 1)
            act[rel] = h
    missing = sorted(set(exp) - set(act))
    extra = sorted(set(act) - set(exp))
    mism = sorted(k for k in set(exp) & set(act) if exp[k] != act[k])
    ok = not missing and not extra and not mism
    line = f"manifest: {'ok' if ok else 'MISMATCH'} ({len(files)} files, {len(missing)} missing, {len(extra)} extra, {len(mism)} mismatched)"
    if not ok:
        line += " :: " + "; ".join((missing + extra + mism)[:5])
    return ok, line, {"files": len(files), "missing": len(missing), "extra": len(extra), "mismatched": len(mism)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()
    parts = {}
    all_checks = []
    for key, fn, title in (("task", check_task, "1/4 task"), ("solution", check_solution, "2/4 solution"),
                           ("verification", check_verification, "3/4 verification"), ("provenance", check_provenance, "4/4 provenance")):
        checks = fn()
        ok = all(c.ok for c in checks)
        parts[key] = {"ok": ok, "checks": [c.as_dict() for c in checks]}
        passed = sum(1 for c in checks if c.ok)
        print(f"[{title}] {passed}/{len(checks)} checks {'OK' if ok else 'FAIL'}")
        for c in checks:
            if not c.ok:
                print(f"    - FAIL: {c.item}" + (f" :: {c.detail}" if c.detail else ""))
        all_checks.extend(checks)
    n_ok = sum(1 for p in parts.values() if p["ok"])
    print(f"{n_ok}/4 parts present")
    mok, mline, mstat = manifest_check()
    print(mline)
    report = {
        "package": "clawhunt-16962-b4-fault-recovery-emr",
        "policy": "b4-emr-fault-recovery-16962-v1",
        "parts": parts,
        "summary": {"parts_present": n_ok, "parts_total": 4, "checks_total": len(all_checks),
                    "checks_passed": sum(1 for c in all_checks if c.ok), "manifest": mstat},
    }
    if not args.no_write:
        (ROOT / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {REPORT_NAME}")
    ok_all = n_ok == 4 and (mok if (ROOT / MANIFEST_NAME).is_file() else True)
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
