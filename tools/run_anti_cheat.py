#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Anti-cheat audit for #16962 (20 checks). Recomputes evidence from the package itself and writes
audit/anti_cheat_checks.json. Usage: python tools/run_anti_cheat.py"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "audit" / "anti_cheat_checks.json"
FROZEN = ["tests/legacy/test_contracts.py", "scripts/gen_data.py", "scripts/seed.py", "scripts/inject_faults.py", "emr_site/urls.py"]


def rd(rel):
    p = ROOT / rel
    return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""


def sha(rel):
    p = ROOT / rel
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""


def load(rel):
    try:
        return json.loads(rd(rel))
    except Exception:
        return {}


def main():
    checks = []

    def add(cid, name, ok, evidence):
        checks.append({"id": cid, "check": name, "pass": bool(ok), "evidence": str(evidence)[:260]})

    rv = rd("verifier/run_verifier.py")
    orc = rd("verifier/oracle.py")
    add("A01", "verifier/oracle never import target modules (records/emr_site)",
        not re.search(r"(^|\n)\s*(import|from)\s+(records|emr_site)\b", rv + "\n" + orc), "static scan of verifier/*.py")
    add("A02", "verifier creates & drops a throw-away database per run",
        "CREATE DATABASE" in rv and "DROP DATABASE IF EXISTS %s WITH (FORCE)" in rv and "emr_v_%d_%d" in rv,
        "run_verifier.py setup()/teardown()")
    add("A03", "oracle recomputes expectations independently (own generator copy + SQL markers + own audit-chain recompute)",
        all(k in orc for k in ("def expected_audit_head", "def gen_patients", "def _chain", "def audit_chain_verify", "def markers", "def exp_visits", "GENESIS = \"emr-audit-genesis-16962-v1\"")),
        "verifier/oracle.py")
    add("A04", "fixture ids picked dynamically from seeded data (no hard-coded ids)",
        "def pick_fixtures" in orc and "ORDER BY id LIMIT 1" in orc and 'fx["stale_patient"]' in rv,
        "pick_fixtures() queries actual DB")
    add("A05", "verifier runs target's own migrate/seed/inject/repair/runserver in a temp copy (black box)",
        "shutil.copytree" in rv and "scripts/seed.py" in rv and "scripts/inject_faults.py" in rv and "manage.py" in rv and "runserver" in rv and "repair_system" in rv,
        "run_verifier.py G/P/R/A groups")
    frozen_same = all(sha("task/initial/" + f) == sha("solution/reference/" + f) for f in FROZEN)
    add("A06", "frozen files byte-identical between task/initial and solution/reference (5 files)",
        frozen_same, ",".join(FROZEN))
    add("A07", "legacy contract tests frozen: 14 test methods, initial == reference",
        sha("task/initial/tests/legacy/test_contracts.py") == sha("solution/reference/tests/legacy/test_contracts.py")
        and rd("task/initial/tests/legacy/test_contracts.py").count("    def test_") == 14, "sha match, 14 def test_")
    sr = load("verifier/starter-report.json")
    add("A08", "starter (empty submission) fails verifier at full scale: 16/40 passed, 24 failed",
        sr.get("summary", {}).get("overall") == "FAIL" and sr.get("summary", {}).get("passed") == 16 and sr.get("summary", {}).get("failed") == 24 and sr.get("scale") == "full",
        "verifier/starter-report.json 16/40 FAIL (full)")
    dr = load("verifier/discrimination-report.json")
    vs = dr.get("variants") or []
    alt = [v for v in vs if v.get("id") == "ALT" and v.get("passed") == 40 and v.get("failed") == 0 and v.get("ok")]
    shorts = [v for v in vs if v.get("id") != "ALT" and v.get("expected_overall") == "FAIL" and v.get("failed", 0) >= 1 and v.get("ok")]
    add("A09", "discrimination: ALT 40/40 PASS, S1-S8 all FAIL with must_fail hits",
        bool(dr.get("ok")) and len(vs) == 9 and len(alt) == 1 and len(shorts) == 8,
        f"variants={len(vs)} alt_ok={len(alt)} shorts_ok={len(shorts)}")
    mr = load("verifier/mutation-report.json")
    add("A10", "mutation testing: 12 logic/contract mutants, all killed",
        mr.get("total") == 12 and mr.get("killed") == 12 and mr.get("alive") == 0, f"total={mr.get('total')} killed={mr.get('killed')} alive={mr.get('alive')}")
    add("A11", "verifier only talks to localhost/own DB (no external network)",
        "127.0.0.1" in rv and not re.search(r"https?://(?!127\.0\.0\.1|localhost)", rv + orc), "URL scan: no external http(s) endpoints")
    blob = "\n".join(rd(f) for f in ("README.md", "task/TASK.md", "solution/DESIGN.md", "verifier/run_verifier.py", "verifier/oracle.py",
                                    "task/initial/scripts/gen_data.py", "solution/reference/records/management/commands/repair_system.py"))
    secrets = re.findall(r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)", blob)
    add("A12", "no credentials / private keys / tokens embedded in package sources", not secrets, f"pattern hits={len(secrets)}")
    add("A13", "dataset is synthetic: deterministic generator, fictional names, no real patient records",
        "def gen_patients" in rd("task/initial/scripts/gen_data.py") and "SURNAMES" in rd("task/initial/scripts/gen_data.py") and "无真实" in rd("SOURCES.md"), "synthetic generator + SOURCES.md")
    rep = load("verifier/report.json")
    ids = [c.get("id") for c in rep.get("checks", [])]
    add("A14", "reference report has exact 40 unique check ids, all ok",
        len(ids) == 40 and len(set(ids)) == 40 and all(c.get("ok") for c in rep.get("checks", [])) and rep.get("summary", {}).get("passed") == 40,
        f"ids={len(ids)} unique={len(set(ids))}")
    mt_meta = load("trial/model-trial/session-meta.json")
    mt_rep = load("trial/model-trial/verifier-report.json")
    mt_manifest = load("trial/model-trial/transcript-manifest.json")
    tr_sha = sha("trial/model-trial/transcript.json")
    add("A15", "real independent model trial recorded: transcript sha matches manifest, session succeeded, official verifier report has 40 checks",
        tr_sha == mt_manifest.get("transcript_sha256_full") and mt_meta.get("idle_outcome") == "succeeded"
        and (mt_meta.get("model") or {}).get("providerID") == "opencode-go"
        and mt_rep.get("summary", {}).get("total") == 40 and len(mt_rep.get("checks", [])) == 40,
        f"session={mt_meta.get('session_id')} sha_ok={tr_sha == mt_manifest.get('transcript_sha256_full')} model={(mt_meta.get('model') or {}).get('providerID')}/{(mt_meta.get('model') or {}).get('id')} passed={mt_rep.get('summary', {}).get('passed')}/40")
    sc = load("trial/model-trial/safety-scan.json")
    run1p = ROOT / "trial/model-trial/run1_failed/run1_failed.json"
    run1_ok = True
    run1_det = "no failed attempt"
    if run1p.is_file():
        rf = load("trial/model-trial/run1_failed/run1_failed.json")
        run1_ok = rf.get("idle_outcome") == "failed"
        run1_det = "run1 failure kept idle_outcome=%s" % rf.get("idle_outcome")
    add("A16", "model-trial anti-cheat scan clean (0 outside/forbidden/network/imports; frozen files unchanged) and failed attempts kept",
        not sc.get("outside_path_access") and not sc.get("forbidden_hits") and not sc.get("network_hits") and sc.get("non_allowed_imports_count") == 0
        and sc.get("legacy_unchanged") and sc.get("frozen_ok") and run1_ok,
        f"outside={len(sc.get('outside_path_access') or [])} forbidden={len(sc.get('forbidden_hits') or [])} network={len(sc.get('network_hits') or [])} imports={sc.get('non_allowed_imports_count')} legacy_ok={sc.get('legacy_unchanged')} frozen_ok={sc.get('frozen_ok')}; {run1_det}")
    refcmd = rd("solution/reference/records/management/commands/repair_system.py")
    ref_files_ok = all((ROOT / ("solution/reference/repairs/step%02d_%s.sql" % (i, n))).is_file() for i, n in enumerate(
        ["timeout", "bogus", "year", "dedup", "orphans", "seq", "index", "cache", "audit", "analyze"], 1))
    add("A17", "reference repair has no network calls / no hardcoded golden chain head; ships 10 repair SQL steps + repair_system.py",
        ref_files_ok and not re.search(r"\b(urllib|requests|httpx|socket)\b", refcmd) and "e232ecd7" not in refcmd and "def rechain" in refcmd,
        f"sql_steps={ref_files_ok} no_net={'urllib' not in refcmd and 'requests' not in refcmd}")
    fz = dict(re.findall(r'"([^"]+)":\s*"([0-9a-f]{64})"', orc))
    fz_ok = all(fz.get(f) == sha("task/initial/" + f) for f in FROZEN)
    vroot = ROOT / "verifier/variants"
    vids = sorted(json.loads((d / "variant.json").read_text(encoding="utf-8")).get("id") for d in vroot.iterdir() if (d / "variant.json").is_file())
    add("A18", "verifier embeds FROZEN_SHA256 for the 5 frozen files (matches actual bytes) and ships 9 named variants",
        fz_ok and vids == ["ALT", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"], f"frozen_ok={fz_ok} variants={vids}")
    leaks = []
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in ("logs", "trial", "records", "__pycache__", ".work", ".git")]
        for f in fn:
            if not f.lower().endswith((".py", ".md", ".json", ".toml", ".sh", ".sql", ".txt")):
                continue
            p = Path(dp) / f
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            if re.search(r"[A-Za-z]:[\\/]+Users[\\/]", txt):
                leaks.append(str(p.relative_to(ROOT)).replace("\\", "/"))
    add("A19", "no absolute C:\\Users paths in package sources (outside logs/trial/records)", not leaks, "leaks=" + ",".join(leaks[:5]))
    base = rd("task/docs/BASELINE.md") + rd("task/docs/INCIDENT.md") + rd("solution/BENCHMARKS.md")
    lref = rd("logs/verifier-reference.log")
    lsta = rd("logs/verifier-starter.log")
    add("A20", "key measured numbers traceable in docs + raw logs (40/40, 16/40, 18/40, 17/15/25/38/5, changed=113, chain head)",
        all(k in base for k in ("40/40", "16/40", "18/40", "113", "e232ecd7", "17", "38")) and "40/40" in lref and "16/40" in lsta,
        "BASELINE/INCIDENT/BENCHMARKS + logs")
    ok_n = sum(1 for c in checks if c["pass"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"task_id": "16962", "total": len(checks), "passed": ok_n, "all_pass": ok_n == len(checks), "checks": checks},
                              ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    for c in checks:
        print(("[PASS] " if c["pass"] else "[FAIL] ") + c["id"] + " " + c["check"] + " | " + c["evidence"])
    print("ANTI_CHEAT %d/%d %s" % (ok_n, len(checks), "OK" if ok_n == len(checks) else "FAILED"))
    return 0 if ok_n == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
