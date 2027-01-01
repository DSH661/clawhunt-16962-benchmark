# Harbor 任务指令（#16962 EMR 医疗故障诊断与恢复）

你的工作区（默认 `/workspace`）是 EMR 病历平台的 **initial 事故现场**（Django 5.2 + psycopg 3 + PostgreSQL 16.10）。
应用代码健康，但数据库被注入连环九故障（f1..f9：序列倒退、孤儿就诊、重复检验、索引缺失、审计链篡改、
缓存触发器丢失、年份错位、年份约束丢失+非法坏行、库级 60ms statement_timeout）。

目标：在工作区新增 `manage.py repair_system`（含只读 `--check`），把事故库**幂等**修复到健康态，
不破坏既有 HTTP API 与 14 条遗留契约测试，使独立 verifier 的 40 项检查全部通过（目标 40/40）：

1. 阅读 `task/TASK.md`（§2 数据模型/API 契约、§3 九类症状、§4 `repair_system` 交付契约、§5 冻结文件与禁止事项），
   以及 `task/docs/INCIDENT.md`、`task/docs/BASELINE.md`、`task/docs/repro.md`。
2. 复现事故：`manage.py migrate` → `scripts/seed.py`（small 或 full）→ `scripts/inject_faults.py` →
   `scripts/inject_faults.py --report` 观察九类标记 → `manage.py test tests.legacy -v 1`。
3. 实现修复：
   - `records/management/commands/repair_system.py`（+ `__init__.py`）与 `repairs/*.sql` 等；
   - `--check` 只读诊断，事故库 exit 非 0（healthy=false，≥10 项非零），健康库 exit 0；
   - 修复按正确顺序消除全部故障（注意：先清坏行/修年份再重建 CHECK；先修孤儿再回填缓存；
     恢复审计明细后重算哈希链；复位库级 statement_timeout；序列置到 max(id)）；
   - 输出单行 JSON：`mode/healthy/changed/verification/chain_head`，`verification` 含题面 §4.3 的 14 个键；
   - 幂等：第二次运行 `changed=0` 且不改库。
4. 自检命令（在包根或工作区）：
   - `python verifier/run_verifier.py --target solution/reference --out verifier/report.json`（40/40 PASS）
   - `python verifier/run_verifier.py --target task/initial --out verifier/starter-report.json`（FAIL，预期 full 16/40；`EMR_VERIFY_SCALE=small` 时 18/40）
   - `python verifier/check_discrimination.py`（ALT 40/40 PASS；S1–S8 FAIL 命中 must_fail）
   - `python tools/mutate_tests.py`（12 变异体 killed）
   - `python tools/check_package.py --no-write`（4/4 parts present + manifest ok）

约束：离线环境、无外部服务/凭证；PostgreSQL 16 通过 `EMR_DB_HOST/PORT/USER/PASSWORD/NAME` 配置；
**不得修改** `tests/legacy/test_contracts.py`、`scripts/gen_data.py`、`scripts/seed.py`、`scripts/inject_faults.py`、
`emr_site/urls.py`（逐字节校验）；不得伪造数据/硬编码结果。Verdict 以 `tests/test.sh`
（调用 `verifier/run_verifier.py --target ${TARGET:-/workspace}`）为准。
