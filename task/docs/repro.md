# 复现指南 repro（#16962 EMR 故障诊断与恢复）

> 造题机为 Windows 11，**无 Docker / make**；下文全部命令均在原生 PostgreSQL 16.10 + Python 3.12 venv
> （Django 5.2.20 / psycopg 3.3.11）上真实执行。`environment/Dockerfile`、`docker-compose.yml`、`Makefile`
> 仅作 Harbor 参考，未在造题机执行（`bash -n` 检查见 `logs/legacy-tests.log`）。

## 1. 环境变量

```powershell
$env:PYTHONUTF8 = "1"
$env:EMR_DB_HOST = "127.0.0.1"
$env:EMR_DB_PORT = "5432"          # 造题机实测用 54330；Docker 内为 5432
$env:EMR_DB_USER = "postgres"
$env:EMR_DB_PASSWORD = ""
$env:EMR_DB_NAME = "emr_scratch"   # 任意空库（需先 CREATE DATABASE）
```

## 2. 事故复现（initial 工作区，small 规模）

```powershell
cd task/initial
python -X utf8 scripts/gen_data.py --check        # {"digest": {...}, "ok": true} + "gen_data --check: OK"
python -X utf8 manage.py migrate --noinput        # Applying records.0001_initial... OK / 0002_recovery_catalog... OK
python -X utf8 scripts/seed.py --scale small      # seed: OK patients=2000 visits=20000 labs=30000 audit=22000 backup=20000 secs≈1.0
python -X utf8 scripts/inject_faults.py           # inject_faults: injected=f1_seq,f2_orphans,...  末行 JSON
python -X utf8 scripts/inject_faults.py --report  # 单行 JSON markers（见 docs/INCIDENT.md §3）
python -X utf8 scripts/inject_faults.py           # 再跑一次：inject_faults: nothing-new (already broken)，injected=[]
python -X utf8 manage.py test tests.legacy -v 1   # Ran 14 tests ... OK（遗留契约测试在全新 test_ 库上运行）
```

说明：`seed.py --scale small` = (2,000 / 20,000 / 30,000)；不带 `--scale` 为 full = (100,000 / 1,000,000 / 1,500,000)。
`seed.py` 可重复运行（`TRUNCATE ... RESTART IDENTITY` 后重新 COPY，并回填缓存/序列/统计信息）。

## 3. 参考解修复（solution/reference，或在 initial 上 `git apply solution/reference-solution.patch`）

```powershell
cd solution/reference
python -X utf8 manage.py repair_system --check   # 事故库：exit 1；JSON mode=check healthy=false，13 项计数非零
python -X utf8 manage.py repair_system           # 修复：exit 0；JSON healthy=true，changed>0，chain_head=<64hex>
python -X utf8 manage.py repair_system           # 幂等：changed=0，healthy=true
python -X utf8 manage.py repair_system --check   # 健康：exit 0，healthy=true，全部计数 0
```

实测（small 规模）：首次修复 `changed=113`（steps: 1,25,39,15,17,1,1,4,5,0；`rechain_updates=5`），
`chain_head=e232ecd76b39d37f6894987c7663325d7d7fee997c972d3b0bcfdf2380159c23`，耗时 0.77 s；
二次运行 `changed=0`，耗时 0.61 s；`visits` 与 `visit_backup` 逐行一致；`lab_results` 恢复为 1..30000。

## 4. 判分器与题包自检

```powershell
cd <pkg>
# 参考解 40/40 PASS（full 或 small；small 约 11 s）
$env:EMR_VERIFY_SCALE = "small"
python -X utf8 verifier/run_verifier.py --target solution/reference --out verifier/report.json
# 空提交 full 16/40 FAIL（small 18/40 FAIL）
python -X utf8 verifier/run_verifier.py --target task/initial --out verifier/starter-report.json
# 区分度：ALT 40/40 PASS；S1–S8 全部 FAIL 且命中 must_fail
python -X utf8 verifier/check_discrimination.py
# 变异测试：12 个单点变异体全部 killed
python -X utf8 tools/mutate_tests.py
# 里程碑检查点：5/5 OK
python -X utf8 milestones/run_all.py
# 题包固定点自检：4/4 parts present + manifest ok
python -X utf8 tools/check_package.py
python -X utf8 tools/make_manifest.py
python -X utf8 tools/check_package.py --no-write
```

verifier 每次运行都用一次性数据库 `emr_v_<pid>_<rand>`（结束 `DROP DATABASE ... WITH (FORCE)`），
不会碰你的开发库。`EMR_VERIFY_SCALE` 默认 `full`；`small` 仅用于快速回归（schema/故障/检查项完全相同）。
若 C: 盘空间紧张，可给 PostgreSQL 建一个位于其他盘的 tablespace 并设置 `EMR_VERIFY_TABLESPACE=<name>`，
verifier 会把一次性库建在该 tablespace 上（可选，非必需）。

## 5. Docker / 容器路径（未在造题机执行）

```bash
docker build -f environment/Dockerfile -t emr-benchmark-16962:latest .
docker run --rm emr-benchmark-16962:latest            # 启动容器内 PostgreSQL，migrate → seed → inject → runserver
# 容器内判分（挂载题包后）：
#   pkg/tests/test.sh  →  verifier/run_verifier.py --target /workspace
```

- Dockerfile 基于 `python:3.12-slim`，安装 `postgresql-16`/`postgresql-client-16`，复制 `task/initial/` 到 `/workspace`，
  默认 `EMR_DB_HOST=127.0.0.1 EMR_DB_PORT=5432 EMR_DB_NAME=emr`（单容器内本地 PostgreSQL，trust 认证）。
- 无外网访问要求；无任何凭证。

## 6. 常见问题

- `scripts/inject_faults.py` 依赖健康种子：空库直接跑会报错/无意义，请先 `migrate` + `seed.py`。
- `repair_system --check` 在事故库必须退出非 0；若退出 0 说明诊断不完整（或库已健康）。
- 连接继承 60ms 超时：任何脚本在事故库上都要先 `SET statement_timeout = 0`（修复入口内部已处理）。
- 端口/库名全部通过环境变量覆盖，不要写死 54329/54330。
