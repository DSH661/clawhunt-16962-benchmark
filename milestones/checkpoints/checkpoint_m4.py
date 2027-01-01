# -*- coding: utf-8 -*-
"""M4 checkpoint: package docs, provenance/license, rubric, records, audit, trial and logs present & consistent."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib


def main():
    det = {}
    t = _lib.read("task/TASK.md")
    det["task_md"] = len(t) > 3000 and all(k in t for k in ("f1_seq", "f9_timeout", "repair_system", "verification", "冻结", "9. **f9"))
    det["instruction"] = len(_lib.read("instruction.md")) > 800 and "repair_system" in _lib.read("instruction.md")
    det["docs"] = all(len(_lib.read("task/docs/" + f)) > 600 for f in ("INCIDENT.md", "BASELINE.md", "repro.md"))
    det["design"] = len(_lib.read("solution/DESIGN.md")) > 1500 and all(k in _lib.read("solution/DESIGN.md") for k in ("f1_seq", "f9_timeout", "rechain", "verifier"))
    det["benchmarks"] = len(_lib.read("solution/BENCHMARKS.md")) > 800 and all(k in _lib.read("solution/BENCHMARKS.md") for k in ("40/40", "16/40", "18/40"))
    rj = _lib.load("rubric.json") or {}
    items = rj.get("items", [])
    cats = set(i.get("category") for i in items)
    ids = [i.get("id") for i in items]
    det["rubric"] = (len(items) >= 25 and len(set(ids)) == len(ids) and all(i.get("criterion") and i.get("method") and i.get("evidence") for i in items)
                     and {"视觉", "功能", "定量"} <= cats)
    lic = _lib.read("LICENSE")
    det["license"] = "MIT" in lic and "训练" in lic and "评测" in lic and "改写" in lic and "training" in lic.lower() and "evaluation" in lic.lower()
    src = _lib.read("SOURCES.md")
    det["sources"] = "合成" in src and "原创" in src and ("无真实" in src or "不含真实" in src) and "MIT" in src
    det["provenance"] = all(len(_lib.read(f)) >= 400 for f in ("README.md", "SOURCES.md", "THIRD-PARTY.md", "UNIQUENESS.md"))
    det["records"] = all((_lib.PKG / f).is_file() for f in ("records/timeline.json", "records/tokens.json", "records/timestamps.md", "records/tokens.md", "records/trajectory_template.json"))
    det["milestones"] = all((_lib.PKG / f).is_file() for f in ("milestones/milestones.md", "milestones/milestones.json", "milestones/run_all.py")) and all(
        (_lib.PKG / ("milestones/checkpoints/checkpoint_m%d.py" % i)).is_file() for i in range(1, 6))
    ac = _lib.load("audit/anti_cheat_checks.json") or {}
    det["audit"] = (_lib.PKG / "audit/ANTI_CHEAT.md").is_file() and bool(ac.get("all_pass"))
    tr = _lib.PKG / "trial" / "TRIAL.md"
    td = _lib.load("trial/trial.json") or {}
    det["trial"] = tr.is_file() and bool(td.get("tiers"))
    mt = _lib.PKG / "trial" / "model-trial" / "transcript.json"
    det["model_trial"] = mt.is_file() and (_lib.PKG / "trial/model-trial/README.md").is_file() and (_lib.load("trial/model-trial/verifier-report.json") or {}).get("summary", {}).get("total") == 40
    logs_ok = True
    for f in ("verifier-reference.log", "verifier-starter.log", "discrimination.log", "mutation.log", "trial.log", "milestones.log",
              "legacy-tests.log", "incident-repro.log", "clean-repro.log", "check_package.log", "anti-cheat.log"):
        p = _lib.PKG / "logs" / f
        if not p.is_file() or p.stat().st_size == 0:
            logs_ok = False
    det["logs"] = logs_ok
    ok = all(det.values())
    _lib.finish("M4", "package docs/provenance/rubric/records/audit/trial/logs complete", ok, det)


if __name__ == "__main__":
    main()
