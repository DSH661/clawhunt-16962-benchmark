# -*- coding: utf-8 -*-
"""M3 checkpoint: independent verifier reports + 9 discrimination variants + 12-kill mutation report."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib

EXPECTED_IDS = [f"G{i:02d}" for i in range(1, 7)] + [f"P{i:02d}" for i in range(1, 8)] + [f"R{i:02d}" for i in range(1, 15)] + \
               [f"A{i:02d}" for i in range(1, 11)] + [f"S{i:02d}" for i in range(1, 4)]
STARTER_FAILS = {"G03", "G04", "P06", "P07", "A03", "A06", "A07", "A08", "S02", "S03"} | {f"R{i:02d}" for i in range(1, 15)}


def main():
    det = {}
    need = ["verifier/run_verifier.py", "verifier/oracle.py", "verifier/check_discrimination.py", "verifier/report.json",
            "verifier/starter-report.json", "verifier/discrimination-report.json", "verifier/mutation-report.json"]
    det["files"] = all((_lib.PKG / f).is_file() for f in need)
    rep = _lib.load("verifier/report.json") or {}
    ids = sorted(c.get("id") for c in rep.get("checks", []))
    s = rep.get("summary", {})
    det["reference"] = (ids == sorted(EXPECTED_IDS) and s.get("total") == 40 and s.get("passed") == 40 and s.get("failed") == 0)
    ir = _lib.load("verifier/starter-report.json") or {}
    iids = sorted(c.get("id") for c in ir.get("checks", []))
    isum = ir.get("summary", {})
    ifails = {c["id"] for c in ir.get("checks", []) if not c.get("ok")}
    det["starter"] = (iids == sorted(EXPECTED_IDS) and isum.get("total") == 40 and isum.get("passed") == 16 and isum.get("failed") == 24 and ifails == STARTER_FAILS and ir.get("scale") == "full")
    vroot = _lib.PKG / "verifier" / "variants"
    vids = []
    if vroot.is_dir():
        for d in sorted(vroot.iterdir()):
            vj = d / "variant.json"
            if vj.is_file():
                try:
                    vids.append(json.loads(vj.read_text(encoding="utf-8")).get("id"))
                except Exception:
                    vids.append("BAD:" + d.name)
    det["variants"] = sorted(v for v in vids if v) == ["ALT", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"]
    dr = _lib.load("verifier/discrimination-report.json") or {}
    vs = dr.get("variants", [])
    alt = [v for v in vs if v.get("id") == "ALT"]
    shorts = [v for v in vs if v.get("id") != "ALT"]
    det["discrimination"] = (bool(dr.get("ok")) and len(vs) == 9 and len(alt) == 1 and alt[0].get("passed") == 40 and alt[0].get("failed") == 0
                             and len(shorts) == 8 and all(v.get("expected_overall") == "FAIL" and v.get("failed", 0) >= 1 and v.get("ok") for v in shorts))
    mr = _lib.load("verifier/mutation-report.json") or {}
    det["mutation"] = (mr.get("total") == 12 and mr.get("killed") == 12 and mr.get("alive") == 0 and len(mr.get("mutants", [])) == 12
                       and all(m.get("killed") for m in mr.get("mutants", [])))
    ok = all(det.values())
    _lib.finish("M3", "verifier reports (reference 40/40, starter 16/40 full) + ALT/S1-S8 discrimination + 12 killed mutants", ok, det)


if __name__ == "__main__":
    main()
