# TRIAL — 三档试做 + 真实独立模型试做（#16962 EMR 故障诊断与恢复）

## 1. 脚本化三档 solve 尝试（官方 verifier 判分，真实 PostgreSQL 16.10）

| 档位 | 说明 | 结果 | 通过/总数 | 失败 ID | 耗时 |
|---|---|---|---:|---|---:|
| empty | empty submission = untouched task/initial workspace (no repair_system  | FAIL | 16/40 | A03, A06, A07, A08, G03, G04, P06, P07, R01, R02, R03, R04, R05, R06, R07, R08, R09, R10, R11, R12, R13, R14, S02, S03 | 146.7 s |
| partial | partial solution = reference with step05 orphan restore omitted (S1-no | FAIL | 34/40 | R01, R03, R05, R14, S02, S03 | 10.8 s |
| full | reference solution (repair_system + repairs/step01..10.sql) | PASS | 40/40 |  | 231.2 s |

- empty（空提交）18/40 FAIL；partial（S1-no-orphans：漏恢复孤儿就诊）34/40 FAIL；full（参考解）40/40 PASS。
- 三档均为官方 `verifier/run_verifier.py` 的真实报告（empty=verifier/starter-report.json；partial=verifier/.work/disc/S1/report.json 或 discrimination-report#S1；full=verifier/report.json）。

## 2. 真实独立模型试做（验收标准 5）

- 详细记录见 `trial/model-trial/README.md`、`transcript.json`、`process.md`、`changed-files.json`、`verifier-report.json`、`safety-scan.json`。
- 会话 `ses_d2deab4e7ffe4m4iUmzd8INETJ`（模型 `opencode-go/deepseek-v4.1-flash`，idle_outcome=`succeeded`）；官方 verifier 对模型最终工作区判分：**40/40 passed，0 failed → PASS**。
- 模型只看到 instruction.md、task/TASK.md、task/docs/* 与 workspace（task/initial 副本），沙箱内没有参考解/判分器；反作弊扫描见 `trial/model-trial/safety-scan.json`。

- 时间戳/token：见 `records/timeline.json`、`records/tokens.json`（真实会话数据）。
