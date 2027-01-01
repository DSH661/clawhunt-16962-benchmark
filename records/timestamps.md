# 时间戳记录（timestamps）

| 阶段 | 完成时间 (UTC) | 距上一阶段 (s) | 说明 |
|---|---|---:|---|
| S1_task_docs | 2027-01-01T16:53:16Z | 0.0 | TASK.md + docs（INCIDENT/BASELINE/repro）定稿 |
| S2_initial | 2027-01-01T16:13:36Z | -2380.2 | initial 工作区（迁移 0001/0002 + scripts + 14 遗留测试）可复现 |
| S3_reference | 2027-01-01T16:14:21Z | 45.1 | 参考解 repair_system.py + repairs/step01..10.sql |
| S4_patch | 2027-01-01T16:31:55Z | 1053.8 | reference-solution.patch 生成并逐字节核对 |
| S5_verifier_ref | 2027-01-01T16:49:50Z | 1075.2 | verifier 参考解报告（40/40 PASS） |
| S6_verifier_starter | 2027-01-01T16:52:41Z | 171.2 | verifier 空提交报告（18/40 FAIL） |
| S7_discrimination | 2027-01-01T16:38:30Z | -851.2 | 9 变体区分度（ALT 40/40；S1–S8 FAIL 命中 must_fail） |
| S8_mutation | 2027-01-01T16:41:22Z | 172.3 | 12 变异体全部 killed |
| S10_trial | 2027-01-01T16:56:48Z | 925.1 | 三档试做 + 真实独立模型试做记录 |
| S11_audit | 2027-01-01T16:43:42Z | -785.8 | 反作弊审计 20/20 |

## 实测等待/长任务（秒）
- seed full reference (full scale)：**72.2 s**（verifier/report.json seed_seconds）
- seed full starter (full scale)：**75.7 s**（verifier/starter-report.json seed_seconds）
- official verifier on reference (full end-to-end incl. 2x repair + legacy tests)：**231.2 s**（verifier/report.json elapsed_seconds）
- official verifier on initial (full end-to-end)：**146.7 s**（verifier/starter-report.json elapsed_seconds）
- discrimination suite: 9 variants sequential (scale=small)：**112.6 s**（verifier/discrimination-report.json sum(secs)）
- mutation suite: 12 mutants (scale=small)：**167.5 s**（verifier/mutation-report.json sum(secs)）
- independent model trial session (wall clock busy->idle)：**556.7 s**（trial/model-trial/session-meta.json）

总墙钟（首阶段到打包完成）：-574.5 秒（-0.16 小时）。
