# 来源与授权（SOURCES）

本 #16962 题包（EMR 医疗系统故障诊断与恢复）为 **100% 原创 + 固定种子合成** 作品，无真实医疗数据、无真实患者/个人隐私、无有效凭证、无第三方受版权限制内容：

| 组成部分 | 来源 | 授权 |
|---|---|---|
| `task/TASK.md`、`task/docs/*`（INCIDENT/BASELINE/repro）、`solution/DESIGN.md`、`solution/BENCHMARKS.md`、`README.md`、`instruction.md`、`rubric.*`、`milestones/`、`trial/`、`audit/`、`records/` | 本会话（W4-16962）原创撰写 | MIT + 中英双语 AI 训练/评测/改写授权（见 `LICENSE`） |
| `task/initial/`（Django 5.2 工程、`records/views.py`、`tests/legacy/test_contracts.py` 14 条契约测试、`scripts/gen_data.py` / `seed.py` / `inject_faults.py`） | 原创代码 | 同上 |
| `solution/reference/`（`records/management/commands/repair_system.py` + `repairs/step01..step10.sql`） | 原创代码 | 同上 |
| `verifier/`（`run_verifier.py` 40 项检查、`oracle.py` 独立 SQL oracle + 生成器副本、`check_discrimination.py`、ALT + S1–S8 共 9 个变体） | 原创代码 | 同上 |
| `tools/`（`check_package.py`、`make_manifest.py`、`mutate_tests.py`、`run_trial.py`、`run_anti_cheat.py`、`gen_records.py`） | 原创代码 | 同上 |
| 合成数据（100,000 患者、1,000,000 就诊、1,500,000 检验、1,100,000 审计事件、1,000,000 备份快照） | `scripts/gen_data.py` 以固定种子 `20260227`（mulberry32）确定性生成；姓名/科室/医生/诊断/检验值均为虚构合成，事故注入由 `scripts/inject_faults.py` 可重复施加 | 同上（纯合成，可自由用于训练与评测） |
| 文档与报告中的全部数字 | 本机真实实测日志（`logs/`、`verifier/*.json`、`trial/`、`records/`） | 同上 |

- **无真实生产数据、无真实 PII**（患者姓名/病历/检验值全部虚构；无身份证号/手机号/银行卡等个人字段）、**无 API key / 密码 / token**。
- 第三方依赖（不随包分发源码）：Django 5.2.20（BSD-3-Clause）、psycopg 3.3.11（LGPL-3.0）、PostgreSQL 16.10（PostgreSQL License）、Python 3.12（PSF）；详见 `THIRD-PARTY.md`。
- 匿名取回后即可离线复现（原生 PostgreSQL 16 + venv），不需要任何外部账号、服务或商业素材。
