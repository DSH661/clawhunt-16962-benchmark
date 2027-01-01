# 实测基准（BENCHMARKS）#16962 EMR 故障诊断与恢复

> 所有数字均来自本机真实运行（Windows 11 x64，Python 3.12 + Django 5.2.20 + psycopg 3.3.11，PostgreSQL 16.10
> at `127.0.0.1:54330`，trust；full 规模的一次性验证库建在 D: tablespace `ts_16962` 上，约 1 GB/库）。
> 原始输出：`logs/verifier-reference.log`、`logs/verifier-starter.log`、`logs/discrimination.log`、`logs/mutation.log`、
> `logs/milestones.log`、`logs/incident-repro.log`、`logs/trial.log`、`verifier/*.json`。

## 1. 官方 verifier（40 项）总览

| 运行 | 规模 | 结果 | 失败 ID | 耗时 | 报告 |
|---|---|---:|---|---:|---|
| `solution/reference`（参考解） | **full**（100k/1M/1.5M） | **40/40 PASS** | — | 231.2 s（seed 72.2 s） | `verifier/report.json` |
| `task/initial`（空提交） | **full** | **16/40 FAIL** | G03,G04,P06,P07,R01–R14,A03,A06,A07,A08,S02,S03（24 项） | 146.7 s（seed 75.7 s） | `verifier/starter-report.json` |
| `solution/reference`（快速回归） | small（2k/20k/30k） | **40/40 PASS** | — | 11.1 s | 同上（scale=small 复核） |
| `task/initial`（快速回归） | small | **18/40 FAIL** | 同上但无 A03/A06（22 项） | 8.6 s | 同上 |

- full 规模空提交多失败两项 **A03**（`GET /api/visits?year=2025&order=asc&page=2`）与 **A06**（`GET /api/labs/abnormal?year=2025`）：
  库级 `statement_timeout=60ms` 在 1M/1.5M 行上把这两个重查询打成 HTTP 500——这正是事故 f9 的真实症状；small 规模查询 <60ms 故通过。
- 分组：G 6（静态/契约）、P 7（事故复现）、R 14（修复结果）、A 10（HTTP API）、S 3（遗留测试与收尾）。

## 2. full 规模（参考解，真实细节）

| 阶段 | 实测 |
|---|---|
| `manage.py migrate` + `scripts/seed.py`（full） | seed 72.2 s；`patients=100000 visits=1000000 labs=1500000 audit_logs=1100000 audit_log_archive=1100000 visit_backup=1000000` |
| oracle 健康种子校验（P03） | 审计链 1,100,000 行 0 失配、链头 == 独立生成器 golden；`visit_backup==visits`、`audit_log_archive==audit_logs` 双向 EXCEPT=0；`stale_cache=0` |
| 注入 f1..f9（P04/P05） | `orphans=881 dup_labs=784 bogus=25 year_mismatch=1912 stale_cache=243 db_settings=1 seq_behind=1 has_index=0 has_constraint=0 has_trigger=0 has_function=0 audit_tampered=275/275`；二次注入 `injected=[]` |
| `repair_system --check`（事故库，P06/P07） | exit 1；JSON `healthy=false`；13 项问题计数全部非零；只读（表摘要与标记不变） |
| `repair_system` 首次（R01） | exit 0；**42.9 s**；`healthy=true`；`changed=4320`；verification 13 项全 0；`chain_head` == oracle golden（64 hex） |
| 修复后校验（R02–R13） | 计数恢复；孤儿 0；坏行 0、年份错位 0；`visits` 与 `visit_backup` 双向 EXCEPT=0；`lab_results` 1..1,500,000；约束存在且已验证（拒绝 2020/2027、接受 2026）；`visits_patient_date_idx (patient_id, visit_date DESC)` + 5 个恢复索引 valid；触发器/函数存在且 enabled 且行为正确（插入/改期/删除）；`stale_cache=0`；序列 `visits=1000000`、`labs=1500000`；`statement_timeout=0`；`audit_logs==audit_log_archive`、1,100,000 行独立链校验 0 失配 |
| 幂等（R14） | 二次 `repair_system`：exit 0、`changed=0`、DB 摘要不变；随后 `--check` exit 0、`healthy=true` |
| API（A01–A10） | `/healthz`、visits 列表/筛选/分页/详情、labs/abnormal、患者摘要（含 stale 切片患者）、`POST /api/visits`（201，`id=1000001=max+1`，`visit_year=2026`）、参数校验与错误信封、`/api/ops/boom` 500 全部与 oracle 全等 |
| 遗留测试（S01–S03） | `Ran 14 tests in 0.049s ... OK`；验证库未被污染；最终库仍 fault-free 且链头不变 |

## 3. small 规模（2k/20k/30k，快速回归基线）

| 阶段 | 实测 |
|---|---|
| seed | 1.0–1.4 s；`patients=2000 visits=20000 labs=30000 audit=22000 backup=20000` |
| 注入标记 | `orphans=17 dup_labs=15 bogus=25 year_mismatch=38 audit_tampered=5/5 stale_cache=3 db_settings=1 has_index=0 has_constraint=0 has_trigger=0 has_function=0` |
| `--check`（事故库） | exit 1；13 项非零（`stale_cache=6`、`chain_problems=18001`、`audit_content=5`、…） |
| `repair_system` 首次 | **0.77–0.85 s**；`changed=113`；steps changed = 1,25,39,15,17,1,1,4,5,0；`rechain_updates=5`；`chain_head=e232ecd76b39d37f6894987c7663325d7d7fee997c972d3b0bcfdf2380159c23` |
| `repair_system` 二次 | 0.61–0.67 s；每步 `changed=0`；`changed=0`；链头不变 |
| 10 条复现命令总墙钟（`logs/incident-repro.log`） | **6.24 s** |

## 4. 区分度（9 变体，`EMR_DISC_SCALE=small`，`verifier/discrimination-report.json`，总 112.6 s）

| 变体 | 做法 | 通过/失败 | 失败 ID | 耗时 |
|---|---|---|---:|---:|
| ALT | raw psycopg 单命令实现（无 `repairs/*.sql`），另一套 SQL 写法 | **40/0 → PASS** | — | 10.5 s |
| S1-no-orphans | 漏 step05（孤儿不恢复） | 34/6 FAIL | R01,R03,R05,R14,S02,S03 | 11.1 s |
| S2-no-dedup | 漏 step04（重复检验不删） | 34/6 FAIL | R01,R02,R05,R14,S02,S03 | 12.9 s |
| S3-no-rechain | 不重算审计哈希链 | 35/5 FAIL | R01,R13,R14,S02,S03 | 11.0 s |
| S4-no-year-fix | 漏 step03（年份错位+约束都不修） | 33/7 FAIL | R01,R04,R05,R06,R14,S02,S03 | 15.1 s |
| S5-no-seq | 漏 step06（序列不复位） | 34/6 FAIL | A08,R01,R11,R14,S02,S03 | 12.8 s |
| S6-no-index | 漏 step07（索引不重建） | 35/5 FAIL | R01,R07,R14,S02,S03 | 12.0 s |
| S7-no-cache-backfill | 重建触发器但不回填缓存 | 34/6 FAIL | A07,R01,R10,R14,S02,S03 | 12.8 s |
| S8-no-constraint | 修年份但不重建 CHECK | 35/5 FAIL | R01,R06,R14,S02,S03 | 14.4 s |

全部 8 个捷径变体命中各自 `must_fail`；`discrimination: ALL OK`。

## 5. 变异测试（12 个单点逻辑/契约变异体，small，`verifier/mutation-report.json`，总 167.5 s）

| Mutant | 变异 | 期望失败 | 实测 killed | 失败 ID（前 4） | 耗时 |
|---|---|---|---|---:|---:|
| M01 | 不删事故坏行 | R04 | ✅ | A07,A08,R01,R02 | 17.5 s |
| M02 | 不修 visit_year 错位 | R04 | ✅ | A07,A08,R01,R02 | 10.1 s |
| M03 | 不删重复检验 | R02 | ✅ | R01,R02,R05,R14 | 15.0 s |
| M04 | 不从 backup 恢复孤儿 | R03 | ✅ | R01,R03,R05,R14 | 13.8 s |
| M05 | 序列只设到 max(id)-1 | R11 | ✅ | A08,R01,R11,R14 | 13.2 s |
| M06 | 索引列序错（ASC） | R07 | ✅ | R07 | 11.3 s |
| M07 | 触发器重建但不回填缓存 | R10 | ✅ | A07,R01,R10,R14 | 14.4 s |
| M08 | 审计明细未真正还原 | R13 | ✅ | R01,R13,R14,S02 | 13.8 s |
| M09 | 跳过哈希链重算 | R13 | ✅ | R01,R13,R14,S02 | 12.4 s |
| M10 | `--check` 永远返回 0 | P06 | ✅ | P06 | 15.9 s |
| M11 | 摘要 `latest_visit_id` 恒 null | A07 | ✅ | A07,S01 | 12.5 s |
| M12 | POST 就诊 `visit_year` 硬编码 2025 | A08 | ✅ | A08,S01 | 17.6 s |

`MUTATION killed=12 alive=0`。

## 6. 里程碑检查点与试做

| 项目 | 实测 |
|---|---|
| `milestones/run_all.py` | **5/5 OK**（M1–M4 实测约 25 s；M5 fresh small verifier 跑 reference 40/40、initial 18/40 + patch 逐字节，约 25 s）；见 `logs/milestones.log` |
| 三档脚本化试做（`trial/trial.json`） | empty = initial（full 16/40 FAIL）；partial = S1-no-orphans（small 34/40 FAIL）；full = reference（full 40/40 PASS） |
| 真实独立模型试做（`trial/model-trial/`） | 隔离沙箱 + 独立会话 `ses_d2deab4e7ffe4m4iUmzd8INETJ`（`opencode-go/deepseek-v4.1-flash` max，557.2 s，37 消息，55 次工具调用，+703 行单文件 `repair_system.py`）；**官方 verifier full 40/40 PASS**（158.2 s，seed 68.1 s，修复命令 11.0 s、changed=4322）；small 亦 40/40；安全扫描 0 违规 |
| clean-repro（全新目录复跑） | `clean-repro: OK`（见 `logs/clean-repro.log`） |

## 7. 复现命令

```powershell
$env:EMR_DB_HOST="127.0.0.1"; $env:EMR_DB_PORT="54330"; $env:EMR_DB_USER="postgres"; $env:EMR_DB_PASSWORD=""
# full 规模（约 4 分钟；建议给 PG 建 D: tablespace 并设 EMR_VERIFY_TABLESPACE=<name>）
$env:EMR_VERIFY_SCALE="full"
python -X utf8 verifier/run_verifier.py --target solution/reference --out verifier/report.json
python -X utf8 verifier/run_verifier.py --target task/initial --out verifier/starter-report.json
# small 规模快速回归（约 12 s / 9 s）
$env:EMR_VERIFY_SCALE="small"
python -X utf8 verifier/run_verifier.py --target solution/reference --out <tmp>/ref_small.json
python -X utf8 verifier/run_verifier.py --target task/initial --out <tmp>/init_small.json
# 区分度 / 变异 / 里程碑
python -X utf8 verifier/check_discrimination.py
python -X utf8 tools/mutate_tests.py
python -X utf8 milestones/run_all.py
```
