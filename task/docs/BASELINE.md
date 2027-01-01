# 基线数据与实测记录 BASELINE（#16962）

## 1. 运行环境

| 项目 | 实测值 |
|---|---|
| 操作系统 | Windows 11 x64（造题机，无 Docker/make） |
| Python | 3.12（venv；Django 5.2.20、psycopg 3.3.11、pytest 等） |
| PostgreSQL | 16.10（原生实例 `127.0.0.1:54330`，user `postgres`，trust；Docker 参考 5432） |
| 磁盘注意 | 全量数据库约数百 MB；造题机 C: 盘紧张时全量验证库放到 D: tablespace（`EMR_VERIFY_TABLESPACE`，可选） |
| 不可执行项 | `environment/Dockerfile` / `docker-compose.yml` / `Makefile` 未在本机执行（仅语法/静态检查）；`solution/solve.sh` 与 `tests/test.sh` 仅 `bash -n` |

## 2. 数据规模与确定性

`scripts/gen_data.py` 固定种子 `SEED=20260227`（mulberry32 uint32），`scripts/gen_data.py --check` 输出：

```json
{"digest": {"patients_200": "c56b6046efe190ff", "visits_200": "7c6cbc8edaa58411", "labs_200": "a2b4e403f5bc3d84"}, "ok": true}
```

| 规模 | patients | visits | lab_results | audit_logs = audit_log_archive | visit_backup |
|---|---:|---:|---:|---:|---:|
| small（`--scale small`） | 2,000 | 20,000 | 30,000 | 22,000 | 20,000 |
| full（默认，无参数） | 100,000 | 1,000,000 | 1,500,000 | 1,100,000 | 1,000,000 |

- 年份分布权重 2021..2026 = 8/14/18/20/20/20%；检验 flag 分布 N/H/L ≈ 88/6/6%；10 种检验、8 科室、12 医生、10 诊断。
- 审计哈希链创世串 `emr-audit-genesis-16962-v1`；每患者一条 `patient.create` + 每就诊一条 `visit.create`；
  full 规模期望链头由 verifier/oracle.py 独立重算（见 `verifier/report.json` P03/R13 证据）。
- 健康种子不变量（`--check` 参照）：`orphans=0`、`dup_ids=0`、`bogus=0`、`year_mismatch=0`、`stale_cache=0`、
  `audit_content=0`、`chain_problems=0`、`db_settings=0`、`seq_behind=0`、`index_missing=0`、`constraint_missing=0`、
  `trigger_missing=0`、`function_missing=0`。

## 3. small 规模实测（2,000 / 20,000 / 30,000）

| 阶段 | 实测结果 |
|---|---|
| `manage.py migrate --noinput` | 0.4 s；`records.0001_initial` + `records.0002_recovery_catalog` OK；`makemigrations --check --dry-run` → No changes detected |
| `scripts/seed.py --scale small` | 1.0–1.4 s；`patients=2000 visits=20000 labs=30000 audit=22000 backup=20000` |
| `scripts/inject_faults.py` | 0.2–0.3 s；injected = f1_seq,f2_orphans,f3_dup_labs,f4_index,f5_audit,f6_cache,f7_year,f8_constraint,f8_bogus,f9_timeout；二次运行 nothing-new |
| 事故标记（`--report`） | `seq_visits=9999 max_visit_id=300000025 orphans=17 dup_labs=15 has_index=0 audit_tampered=5/5 has_trigger=0 has_function=0 stale_cache=3 year_mismatch=38 has_constraint=0 bogus_rows=25 db_settings=1 visits=20025 labs=30015` |
| `repair_system --check`（事故库） | exit 1；`healthy=false`；13 项计数非零（stale_cache=6, chain_problems=18001, audit_content=5, ...） |
| `repair_system`（首次） | exit 0；0.77 s；`changed=113`；steps changed = 1,25,39,15,17,1,1,4,5,0；`rechain_updates=5`；`chain_head=e232ecd76b39d37f6894987c7663325d7d7fee997c972d3b0bcfdf2380159c23`；所有 verification 计数 0 |
| `repair_system`（二次，幂等） | exit 0；0.61 s；每步 changed=0；`changed=0`；链头不变 |
| `repair_system --check`（健康） | exit 0；`healthy=true`；全部计数 0 |
| 修复后一致性 | `visits` 与 `visit_backup` 双向 EXCEPT = 0；`lab_results` 计数 30,000、id 范围 1..30000；`audit_logs` 与 `audit_log_archive` 双向 EXCEPT = 0；独立重算审计链 0 失配 |
| 遗留契约测试 | `manage.py test tests.legacy -v 1` → Ran 14 tests ... OK（初始与参考解均通过） |

## 4. verifier 实测（40 项；small 规模快速回归与 full 规模正式报告）

| 运行 | 规模 | 结果 | 耗时 |
|---|---|---|---|
| `--target solution/reference` | small | **40/40 PASS**（G 6/6, P 7/7, R 14/14, A 10/10, S 3/3） | 11.1 s |
| `--target task/initial` | small | **18/40 FAIL**（失败 G03,G04,P06,P07,R01–R14,A07,A08,S02,S03） | 8.6 s |
| `--target task/initial` | full | **16/40 FAIL**（多出 A03/A06：full 规模下 60ms 库级超时使两个重查询返回 500） | 146.7 s（seed 75.7 s） |
| 区分度 `check_discrimination.py` | small | ALT 40/40 PASS；S1–S8 全部 FAIL 且命中 must_fail | 94.4 s（9 变体） |
| 变异 `tools/mutate_tests.py` | small | 12/12 killed，alive=0 | 119.8 s |
| full 规模报告 | full | 见 §5 | 见 §5 |

## 5. full 规模实测（100,000 / 1,000,000 / 1,500,000；PostgreSQL 16.10，一次性库建于 D: tablespace）

`python verifier/run_verifier.py --target solution/reference --out verifier/report.json`（`EMR_VERIFY_SCALE=full`，`logs/verifier-reference.log`）：

| 阶段 | full 实测结果 |
|---|---|
| 判分总耗时 | **231.2 s**（含两次 full 修复、两次 `--check`、独立审计链重算、API 与 14 条遗留测试） |
| `migrate` + full `seed.py` | seed **72.2 s**；精确计数 `patients=100000 visits=1000000 labs=1500000 audit_logs=1100000 audit_log_archive=1100000 visit_backup=1000000` |
| 事故注入（oracle 确认） | `orphans=881 dup_labs=784 bogus=25 year_mismatch=1912 stale_cache=243 db_settings=1 seq_behind=1 has_index=0 has_constraint=0 has_trigger=0 has_function=0 audit_tampered=275/275`（`P04` 证据） |
| `repair_system --check`（事故库） | exit 1；`healthy=false`；13 项问题计数全部非零（`P06`） |
| `repair_system` 首次修复 | exit 0；**42.9 s**；`changed=4320`；`healthy=true`；`verification` 全 0；`chain_head` == oracle golden（1,100,000 行独立链校验 0 失配） |
| `repair_system` 二次（幂等） | exit 0；`changed=0`；DB 摘要不变；随后 `--check` exit 0（`R14`） |
| 序列/超时 | `seq_visits=1000000=max_visit`、`seq_labs=1500000=max_lab`；`SHOW statement_timeout=0`，`pg_db_role_setting=0` |
| API 新建就诊 | `POST /api/visits` 201，新 `id=1000001 = max(id)+1`，`visit_year=2026` 推导正确 |
| 遗留契约测试 | `Ran 14 tests in 0.049s ... OK` |
| 参考解报告 | **40/40 PASS**（G 6/6、P 7/7、R 14/14、A 10/10、S 3/3）→ `verifier/report.json` |

空提交（`task/initial`，`verifier/starter-report.json`，full）：**16/40 FAIL**（失败 24 项：G03,G04,P06,P07,R01–R14,A03,A06,A07,A08,S02,S03）；耗时 146.7 s（seed 75.7 s）；full 报告见 `logs/verifier-starter.log`（small 规模为 18/40 FAIL、22 项失败）。
