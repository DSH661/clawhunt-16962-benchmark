#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate records/ (timeline.json, timestamps.md, tokens.json, tokens.md, trajectory_template.json)
from real artifacts, reports and measured logs. Usage: python tools/gen_records.py"""
import datetime
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REC = ROOT / "records"


def mt(rel):
    p = ROOT / rel
    return os.path.getmtime(p) if p.exists() else None


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def load(rel):
    try:
        return json.loads((ROOT / rel).read_text(encoding="utf-8"))
    except Exception:
        return {}


def chars(*rels):
    n = 0
    for r in rels:
        p = ROOT / r
        if p.is_file():
            n += len(p.read_text(encoding="utf-8", errors="replace"))
        elif p.is_dir():
            for f in p.rglob("*"):
                if f.is_file() and "__pycache__" not in str(f) and f.suffix in (".md", ".py", ".json", ".txt", ".toml", ".sql"):
                    n += len(f.read_text(encoding="utf-8", errors="replace"))
    return n


def main():
    REC.mkdir(exist_ok=True)
    rep = load("verifier/report.json")
    sta = load("verifier/starter-report.json")
    dr = load("verifier/discrimination-report.json")
    mr = load("verifier/mutation-report.json")
    mt_meta = load("trial/model-trial/session-meta.json")
    stages = [
        ("S1_task_docs", "TASK.md + docs（INCIDENT/BASELINE/repro）定稿", "task/docs/repro.md"),
        ("S2_initial", "initial 工作区（迁移 0001/0002 + scripts + 14 遗留测试）可复现", "task/initial/scripts/inject_faults.py"),
        ("S3_reference", "参考解 repair_system.py + repairs/step01..10.sql", "solution/reference/records/management/commands/repair_system.py"),
        ("S4_patch", "reference-solution.patch 生成并逐字节核对", "solution/reference-solution.patch"),
        ("S5_verifier_ref", "verifier 参考解报告（40/40 PASS）", "verifier/report.json"),
        ("S6_verifier_starter", "verifier 空提交报告（18/40 FAIL）", "verifier/starter-report.json"),
        ("S7_discrimination", "9 变体区分度（ALT 40/40；S1–S8 FAIL 命中 must_fail）", "verifier/discrimination-report.json"),
        ("S8_mutation", "12 变异体全部 killed", "verifier/mutation-report.json"),
        ("S9_milestones", "5 个里程碑检查点 5/5 OK", "logs/milestones.log"),
        ("S10_trial", "三档试做 + 真实独立模型试做记录", "trial/TRIAL.md"),
        ("S11_audit", "反作弊审计 20/20", "audit/anti_cheat_checks.json"),
        ("S12_clean_repro", "全新目录 clean-repro 复跑 OK", "logs/clean-repro.log"),
        ("S13_package", "check_package 4/4 parts + MANIFEST 固定点", "package-report.json"),
    ]
    tl = []
    prev = None
    for sid, desc, rel in stages:
        ts = mt(rel)
        if ts is None:
            continue
        tl.append({"stage": sid, "description": desc, "artifact": rel, "completed_at": iso(ts), "epoch": round(ts, 1),
                   "elapsed_from_prev_s": round(ts - prev, 1) if prev else 0.0, "wait_seconds": 0.0})
        prev = ts
    waits = []
    if rep.get("seed_seconds") is not None:
        waits.append({"what": "seed full reference (%s scale)" % rep.get("scale"), "seconds": rep.get("seed_seconds"), "where": "verifier/report.json seed_seconds"})
    if sta.get("seed_seconds") is not None:
        waits.append({"what": "seed full starter (%s scale)" % sta.get("scale"), "seconds": sta.get("seed_seconds"), "where": "verifier/starter-report.json seed_seconds"})
    if rep.get("elapsed_seconds") is not None:
        waits.append({"what": "official verifier on reference (full end-to-end incl. 2x repair + legacy tests)", "seconds": rep.get("elapsed_seconds"), "where": "verifier/report.json elapsed_seconds"})
    if sta.get("elapsed_seconds") is not None:
        waits.append({"what": "official verifier on initial (full end-to-end)", "seconds": sta.get("elapsed_seconds"), "where": "verifier/starter-report.json elapsed_seconds"})
    if dr.get("variants"):
        waits.append({"what": "discrimination suite: 9 variants sequential (scale=%s)" % dr.get("scale"), "seconds": round(sum(v.get("secs", 0) for v in dr["variants"]), 1), "where": "verifier/discrimination-report.json sum(secs)"})
    if mr.get("mutants"):
        waits.append({"what": "mutation suite: 12 mutants (scale=%s)" % mr.get("scale"), "seconds": round(sum(m.get("secs", 0) for m in mr["mutants"]), 1), "where": "verifier/mutation-report.json sum(secs)"})
    if mt_meta.get("time_busy_utc") and mt_meta.get("time_idle_utc"):
        try:
            t0 = datetime.datetime.fromisoformat(mt_meta["time_busy_utc"].replace("Z", "+00:00"))
            t1 = datetime.datetime.fromisoformat(mt_meta["time_idle_utc"].replace("Z", "+00:00"))
            waits.append({"what": "independent model trial session (wall clock busy->idle)", "seconds": round((t1 - t0).total_seconds(), 1), "where": "trial/model-trial/session-meta.json"})
        except Exception:
            pass
    tl.append({"stage": "WAITS", "description": "measured waits / long-running steps (seconds)", "waits": waits})
    total_s = round(tl[-2]["epoch"] - tl[0]["epoch"], 1) if len(tl) >= 2 else None
    timeline = {"task_id": "16962", "generated_at": iso(time.time()), "stages": tl,
                "total_wall_seconds": total_s, "total_wall_hours": round(total_s / 3600.0, 2) if total_s else None,
                "note": "stage timestamps = real artifact mtimes on the authoring host (UTC); waits from verifier/trial JSON evidence"}
    (REC / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    md = ["# 时间戳记录（timestamps）", "", "| 阶段 | 完成时间 (UTC) | 距上一阶段 (s) | 说明 |", "|---|---|---:|---|"]
    for s in tl:
        if s.get("stage") == "WAITS":
            continue
        md.append("| %s | %s | %.1f | %s |" % (s["stage"], s["completed_at"], s["elapsed_from_prev_s"], s["description"]))
    md.append("")
    md.append("## 实测等待/长任务（秒）")
    for w in waits:
        md.append("- %s：**%s s**（%s）" % (w["what"], w["seconds"], w["where"]))
    md.append("")
    md.append("总墙钟（首阶段到打包完成）：%s 秒（%.2f 小时）。" % (total_s, (total_s or 0) / 3600.0))
    (REC / "timestamps.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")

    rows = [
        ("task docs (TASK.md + docs/)", chars("task/TASK.md", "task/docs")),
        ("initial workspace (code + migrations + scripts + tests)", chars("task/initial")),
        ("reference solution (code + repairs + DESIGN + BENCHMARKS)", chars("solution/reference", "solution/DESIGN.md", "solution/BENCHMARKS.md")),
        ("verifier (run_verifier + oracle + check_discrimination + variants)", chars("verifier/run_verifier.py", "verifier/oracle.py", "verifier/check_discrimination.py", "verifier/variants")),
        ("package docs / rubric / milestones / trial / audit / records", chars("README.md", "instruction.md", "rubric.md", "rubric.json", "milestones", "trial", "audit", "records")),
        ("raw logs (logs/)", chars("logs")),
    ]
    tok_rows = [{"scope": n, "chars": c, "est_tokens_char_over_4": int(round(c / 4.0))} for n, c in rows]
    tok = {
        "task_id": "16962",
        "generated_at": iso(time.time()),
        "note": "Artifact token estimates use chars/4 (rough; marked as estimate). Real LLM session tokens come from the OpenCode session DB (session-meta.json) and are recorded verbatim.",
        "artifact_estimates": tok_rows,
        "artifact_estimate_total": {"chars": sum(r["chars"] for r in tok_rows), "est_tokens_char_over_4": sum(r["est_tokens_char_over_4"] for r in tok_rows)},
        "real_sessions": {},
    }
    if mt_meta:
        tok["real_sessions"]["model_trial"] = {
            "session_id": mt_meta.get("session_id"), "model": mt_meta.get("model"),
            "tokens": mt_meta.get("tokens_session_row"), "cost": mt_meta.get("cost"),
            "message_count": mt_meta.get("message_count"), "tool_counts": mt_meta.get("tool_counts"),
            "wall_seconds": waits[-1]["seconds"] if waits and "model trial" in waits[-1]["what"] else None,
        }
    try:
        import sqlite3
        dbp = os.path.expanduser("~/.local/share/opencode/opencode.db")
        if os.path.isfile(dbp):
            con = sqlite3.connect("file:%s?mode=ro" % dbp.replace("\\", "/"), uri=True)
            rows = con.execute(
                "SELECT id, title, tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, cost, time_created, time_updated, idle_outcome, directory "
                "FROM session_v2 WHERE directory LIKE '%build/16962' AND title LIKE 'W4-16962%' ORDER BY time_created").fetchall()
            builds = []
            for row in rows:
                builds.append({"session_id": row[0], "title": row[1],
                               "tokens": {"input": row[2], "output": row[3], "reasoning": row[4], "cache_read": row[5], "cache_write": row[6]},
                               "cost": row[7], "time_created_utc": iso((row[8] or 0) / 1000.0), "time_updated_utc": iso((row[9] or 0) / 1000.0),
                               "idle_outcome": row[10], "directory": row[11]})
            if builds:
                tok["real_sessions"]["build_sessions"] = builds
                tok["real_sessions"]["build_session"] = builds[-1]
                tok["real_sessions"]["build_sessions_total_tokens"] = {
                    k: sum((b["tokens"] or {}).get(k, 0) or 0 for b in builds) for k in ("input", "output", "reasoning", "cache_read", "cache_write")}
            con.close()
    except Exception:
        pass
    (REC / "tokens.json").write_text(json.dumps(tok, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    tmd = ["# Token / 规模记录（tokens）", "", "## 1. 题包产物规模（chars/4 估算，标记为估算）", "", "| 范围 | 字符数 | ≈tokens (char/4) |", "|---|---:|---:|"]
    for r in tok_rows:
        tmd.append("| %s | %d | %d |" % (r["scope"], r["chars"], r["est_tokens_char_over_4"]))
    tmd.append("| **合计** | **%d** | **%d** |" % (tok["artifact_estimate_total"]["chars"], tok["artifact_estimate_total"]["est_tokens_char_over_4"]))
    tmd.append("")
    tmd.append("## 2. 真实 LLM 会话 token（OpenCode 会话库原始值）")
    for k, v in tok["real_sessions"].items():
        if k == "build_sessions":
            for b in v:
                tmd.append("- **build session** `%s`（%s，%s）：tokens=%s；cost=%s；created=%s；updated=%s" % (b["session_id"], b["title"], b["idle_outcome"], b["tokens"], b["cost"], b["time_created_utc"], b["time_updated_utc"]))
        elif k == "build_sessions_total_tokens":
            tmd.append("- **build sessions 合计 tokens**：%s" % v)
        else:
            tmd.append("- **%s**：session `%s`；tokens=%s；cost=%s；messages=%s；tools=%s" % (k, v.get("session_id"), v.get("tokens"), v.get("cost"), v.get("message_count"), v.get("tool_counts")))
    tmd.append("")
    tmd.append("> 说明：真实独立模型试做的 token 取自 `trial/model-trial/session-meta.json`（会话库原值）；本构建会话 token 取自会话库（若可用）。其余为 chars/4 粗估。")
    (REC / "tokens.md").write_text("\n".join(tmd) + "\n", encoding="utf-8", newline="\n")
    traj = {
        "task_id": "16962",
        "template": [
            {"phase": "reproduce", "goal": "复现事故并记录 f1..f9 标记", "commands": ["manage.py migrate --noinput", "scripts/seed.py --scale small", "scripts/inject_faults.py", "scripts/inject_faults.py --report"]},
            {"phase": "diagnose", "goal": "用只读 SQL 定位每类故障范围与快照来源", "hints": ["visit_backup", "audit_log_archive", "pg_db_role_setting", "pg_trigger", "pg_indexes", "pg_constraint"]},
            {"phase": "repair", "goal": "实现 manage.py repair_system（按依赖顺序、幂等）", "contract": "task/TASK.md §4"},
            {"phase": "verify", "goal": "自测 --check / 二次幂等 / 14 遗留测试 / API", "commands": ["manage.py repair_system --check", "manage.py repair_system", "manage.py test tests.legacy -v 1"]},
        ],
        "note": "轨迹模板供评审对照；真实执行轨迹见 trial/model-trial/process.md 与 transcript.json。",
    }
    (REC / "trajectory_template.json").write_text(json.dumps(traj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("records: %d stages, %d waits, sessions=%s" % (len([s for s in tl if s.get("stage") != "WAITS"]), len(waits), list(tok["real_sessions"].keys())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
