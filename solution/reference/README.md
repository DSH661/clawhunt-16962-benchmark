# EMR 病历调阅平台 — initial workspace（#16962 故障诊断与恢复）

Django 5.2 + psycopg 3 + PostgreSQL 16.10 的合成 EMR（电子病历）子系统：患者 / 就诊 / 检验结果 /
审计日志，提供病历列表、病历详情、检验查询、异常检验、患者摘要与新建就诊等 JSON API。
全部数据由 `scripts/gen_data.py` 确定性生成（无真实患者、无真实 PII）。

本仓库是**事故现场**：应用代码本身是健康的，但数据库可能被 `scripts/inject_faults.py` 注入
「连环九故障」（f1..f9：序列倒退、孤儿就诊、重复检验、索引缺失、审计链被篡改、缓存触发器丢失、
年份错位、年份约束丢失+非法坏行、库级 60ms statement_timeout）。症状、诊断线索与修复验收要求
见 `task/TASK.md` 与 `task/docs/INCIDENT.md`（随题包提供；若只有 workspace，请以题面为准）。

## 快速开始（原生 PostgreSQL 16，本机实测路径）

```powershell
$env:PYTHONUTF8 = "1"
$env:EMR_DB_HOST = "127.0.0.1"; $env:EMR_DB_PORT = "54329"; $env:EMR_DB_USER = "postgres"
$env:EMR_DB_NAME = "emr_dev"
python -X utf8 scripts/gen_data.py --check       # 确定性自检（无 DB）
python -X utf8 manage.py migrate --noinput       # 0001_initial + 0002_recovery_catalog
python -X utf8 scripts/seed.py --scale small     # 2,000 / 20,000 / 30,000（默认 full：100k / 1M / 1.5M）
python -X utf8 scripts/inject_faults.py          # 注入九类故障（幂等）
python -X utf8 scripts/inject_faults.py --report # 查看故障量化标记（单行 JSON）
python -X utf8 manage.py test tests.legacy -v 1  # 14 条既有契约测试
python -X utf8 manage.py runserver 127.0.0.1:8000 --noreload
```

- 环境变量：`EMR_DB_NAME/EMR_DB_HOST/EMR_DB_PORT/EMR_DB_USER/EMR_DB_PASSWORD`、`EMR_DEBUG`、`EMR_SECRET_KEY`。
- `scripts/bench.py --base http://127.0.0.1:8000`：轻量 HTTP 负载探针（纯标准库）。
- `Dockerfile` / `docker-compose.yml` / `Makefile` 仅作参考（造题机无 Docker/make，未在本机执行）。
- 交付要求：新增 `manage.py repair_system`（含 `--check`），只修复数据库、不破坏既有 API 与 14 条遗留契约测试。
  契约细节见题包 `task/TASK.md` §4，故障清单见 `task/docs/INCIDENT.md`。
