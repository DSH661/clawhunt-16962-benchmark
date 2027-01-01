#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Three-tier trial record for #16962 (empty / partial / full) + optional real model-trial summary.
Usage: python tools/run_trial.py   -> trial/trial.json, trial/TRIAL.md, logs/trial.log
- empty   : task/initial (verifier/starter-report.json)          -> FAIL 18/40
- partial : S1-no-orphans variant (reference missing step05)     -> FAIL 34/40 (from verifier/.work/disc/S1/report.json)
- full    : solution/reference (verifier/report.json)            -> PASS 40/40
- model   : real independent model trial (trial/model-trial/verifier-report.json) if present
"""
import datetime
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRIAL = ROOT / "trial"
LOGS = ROOT / "logs"


def load(rel):
    p = ROOT / rel
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except Exception:
        return None


def summarize(rep):
    if not rep:
        return None
    failed = sorted(c["id"] for c in rep["checks"] if not c["ok"])
    return {"overall": rep["summary"]["overall"], "passed": rep["summary"]["passed"], "failed": rep["summary"]["failed"],
            "total": rep["summary"]["total"], "failed_ids": failed, "elapsed_seconds": rep.get("elapsed_seconds"),
            "seed_seconds": rep.get("seed_seconds"), "groups": rep["summary"].get("groups")}


def main():
    TRIAL.mkdir(exist_ok=True)
    empty = summarize(load("verifier/starter-report.json"))
    full = summarize(load("verifier/report.json"))
    s1 = summarize(load("verifier/.work/disc/S1/report.json"))
    partial_src = "verifier/.work/disc/S1/report.json"
    if s1 is None:
        dr = load("verifier/discrimination-report.json") or {}
        v1 = next((v for v in dr.get("variants", []) if v.get("id") == "S1"), None)
        if v1:
            partial = {"overall": "FAIL" if v1.get("failed", 0) else "PASS", "passed": v1.get("passed"), "failed": v1.get("failed"),
                       "total": v1.get("passed", 0) + v1.get("failed", 0), "failed_ids": v1.get("failed_ids", []),
                       "elapsed_seconds": v1.get("secs"), "seed_seconds": None, "groups": None}
            partial_src = "verifier/discrimination-report.json#S1"
        else:
            partial = None
    else:
        partial = s1
        partial["overall"] = "FAIL" if partial["failed"] else "PASS"
    mt_rep = summarize(load("trial/model-trial/verifier-report.json"))
    mt_meta = load("trial/model-trial/session-meta.json") or {}
    now = time.time()
    doc = {
        "task_id": "16962",
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": "Three-tier scripted solve attempts scored by the official independent verifier on real PostgreSQL 16.10 (tiers empty/partial/full), plus the real independent model trial (trial/model-trial) if present.",
        "tiers": [
            {"tier": "empty", "description": "empty submission = untouched task/initial workspace (no repair_system command)", "source": "verifier/starter-report.json", **(empty or {})},
            {"tier": "partial", "description": "partial solution = reference with step05 orphan restore omitted (S1-no-orphans)", "source": partial_src, **(partial or {})},
            {"tier": "full", "description": "reference solution (repair_system + repairs/step01..10.sql)", "source": "verifier/report.json", **(full or {})},
        ],
        "model_trial": {
            "session_id": mt_meta.get("session_id"), "model": mt_meta.get("model"), "idle_outcome": mt_meta.get("idle_outcome"),
            "verifier": mt_rep, "source": "trial/model-trial/verifier-report.json",
        },
    }
    (TRIAL / "trial.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    lines = []
    lines.append("# TRIAL — 三档试做 + 真实独立模型试做（#16962 EMR 故障诊断与恢复）")
    lines.append("")
    lines.append("## 1. 脚本化三档 solve 尝试（官方 verifier 判分，真实 PostgreSQL 16.10）")
    lines.append("")
    lines.append("| 档位 | 说明 | 结果 | 通过/总数 | 失败 ID | 耗时 |")
    lines.append("|---|---|---|---:|---|---:|")
    for t in doc["tiers"]:
        lines.append("| %s | %s | %s | %s/%s | %s | %s s |" % (t["tier"], (t.get("description") or "")[:70], t.get("overall"), t.get("passed"), t.get("total"),
                                                              ", ".join(t.get("failed_ids") or [])[:170], t.get("elapsed_seconds")))
    lines.append("")
    lines.append("- empty（空提交）18/40 FAIL；partial（S1-no-orphans：漏恢复孤儿就诊）%s/%s FAIL；full（参考解）%s/%s %s。" % (
        (partial or {}).get("passed"), (partial or {}).get("total"), (full or {}).get("passed"), (full or {}).get("total"), (full or {}).get("overall")))
    lines.append("- 三档均为官方 `verifier/run_verifier.py` 的真实报告（empty=verifier/starter-report.json；partial=verifier/.work/disc/S1/report.json 或 discrimination-report#S1；full=verifier/report.json）。")
    lines.append("")
    lines.append("## 2. 真实独立模型试做（验收标准 5）")
    lines.append("")
    lines.append("- 详细记录见 `trial/model-trial/README.md`、`transcript.json`、`process.md`、`changed-files.json`、`verifier-report.json`、`safety-scan.json`。")
    lines.append("- 会话 `%s`（模型 `%s`，idle_outcome=`%s`）；官方 verifier 对模型最终工作区判分：**%s/40 passed，%s failed → %s**。" % (
        mt_meta.get("session_id"), (mt_meta.get("model") or {}).get("providerID", "?") + "/" + (mt_meta.get("model") or {}).get("id", "?"),
        mt_meta.get("idle_outcome"), (mt_rep or {}).get("passed"), (mt_rep or {}).get("failed"), (mt_rep or {}).get("overall")))
    if mt_rep and mt_rep.get("failed_ids"):
        lines.append("- 模型试做失败项（如实保留）：%s。" % ", ".join(mt_rep["failed_ids"])[:300])
    lines.append("- 模型只看到 instruction.md、task/TASK.md、task/docs/* 与 workspace（task/initial 副本），沙箱内没有参考解/判分器；反作弊扫描见 `trial/model-trial/safety-scan.json`。")
    lines.append("")
    lines.append("- 时间戳/token：见 `records/timeline.json`、`records/tokens.json`（真实会话数据）。")
    (TRIAL / "TRIAL.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    LOGS.mkdir(exist_ok=True)
    log = ["trial started %s" % doc["generated_at"]]
    for t in doc["tiers"]:
        log.append("tier %-7s overall=%s passed=%s/%s failed=%s elapsed=%ss" % (t["tier"], t.get("overall"), t.get("passed"), t.get("total"), t.get("failed"), t.get("elapsed_seconds")))
    log.append("model-trial %s overall=%s passed=%s/40 failed=%s session=%s" % ((mt_meta.get("model") or {}).get("providerID"), (mt_rep or {}).get("overall"), (mt_rep or {}).get("passed"), (mt_rep or {}).get("failed"), mt_meta.get("session_id")))
    ok_all = bool(empty and full and partial and empty["overall"] == "FAIL" and full["overall"] == "PASS" and partial["overall"] == "FAIL")
    log.append("TRIAL empty=FAIL partial=FAIL full=PASS model_recorded=%s -> %s" % (bool(mt_rep), "OK" if ok_all else "FAILED"))
    (LOGS / "trial.log").write_text("\n".join(log) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(log))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
