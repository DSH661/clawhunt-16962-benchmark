# #16962 EMR 医疗系统故障诊断与恢复（Harbor 任务说明）

> 业务域：医疗 EMR（电子病历）· 任务类型：生产事故故障诊断与恢复 · 难度：专家 · 超长程工程任务（Ultra Long Horizon）
> 任务目录：`task/initial/`（= 事故现场工作区，Django 5.2 + psycopg 3 + PostgreSQL 16.10）
> 判分入口：`tests/test.sh` → `verifier/run_verifier.py`（独立黑盒，40 项检查，5 组 G/P/R/A/S）

---

## 1. 背景与事故现场

你是某三甲医院 EMR（电子病历）平台的值班 SRE。平台是一个 Django 5.2 + PostgreSQL 16.10 的
病历调阅/检验查询/就诊登记后端，合成数据规模（默认 full）：

- `patients` 100,000 行；`visits` 1,000,000 行；`lab_results` 1,500,000 行；
- `audit_logs` = `patients + visits`（200,000 + 1,000,000 = 1,200,000 行，写前审计哈希链）；`audit_log_archive` 为同规模逐夜快照；
- `visit_backup` 1,000,000 行（`visits` 的逐夜快照）。

2027-01-01 凌晨一次「事故批次」上线后，平台出现连环症状：新建就诊报 500、病历详情 404、
列表/检验计数翻倍、患者摘要「最近就诊」过期、按年份检索错乱、审计哈希链校验失败、
DB 级 `statement_timeout` 被钉死在 60ms 导致重查询全部超时。应用代码本身没有 bug——
**故障全部位于数据库数据与数据库结构层面**，由 `scripts/inject_faults.py` 可重复地注入（九类故障 f1..f9）。

**你的任务**：编写并交付 `manage.py repair_system`（含 `--check` 只读诊断模式），把事故库
**幂等**修复到健康态，通过独立黑盒 verifier 的 40 项检查（参考解 40/40，初始现场 full 规模 16/40、small 规模 18/40，均不通过）。
详细事故现象、数据模型、API 契约与交付契约见下文；事故时间线与复现见 `task/docs/INCIDENT.md`、
`task/docs/BASELINE.md`、`task/docs/repro.md`。

---

## 2. 数据模型与 API 契约

### 2.1 表与数据库对象（迁移 `records.0001_initial` + `records.0002_recovery_catalog`）

| 表 | 关键列 | 约束/索引/触发器（健康态） |
|---|---|---|
| `patients` | `id, mrn, name, gender, birth_year, created_at, last_visit_id, last_visit_date` | `mrn` 唯一；后两列是冗余缓存（由触发器维护） |
| `visits` | `id, patient_id, visit_year, visit_date, department, doctor, diagnosis_code, note, created_at` | `patient_id` 外键→`patients.id`；CHECK `visits_visit_year_check`（`visit_year BETWEEN 2021 AND 2026`）；索引 `visits_patient_date_idx (patient_id, visit_date DESC)`、`visits_year_date_idx (visit_year, visit_date DESC)` |
| `lab_results` | `id, visit_id, patient_id, result_year, test_code, value_num, unit, flag, result_at` | 外键→`visits.id` / `patients.id`；索引 `labs_visit_result_idx (visit_id, result_at DESC)`、`labs_year_test_idx (result_year, test_code, result_at DESC)`、`labs_abnormal_year_idx (result_year, result_at DESC) WHERE flag IN ('H','L')`、`labs_abnormal_any_idx (result_at DESC) WHERE flag IN ('H','L')` |
| `audit_logs` | `id, actor, action, object_type, object_id, detail, created_at, chain_hash` | 写前审计哈希链：`chain_hash = sha256(prev + "|" + object_type + "|" + object_id + "|" + action + "|" + detail)`，首条 `prev = sha256("emr-audit-genesis-16962-v1")` |
| `audit_log_archive` | 同 `audit_logs` | 事故前逐夜完整快照（干净链，可用于恢复被篡改的明细） |
| `visit_backup` | 同 `visits` 列（无外键） | `visits` 逐夜快照（可恢复被改写的 `patient_id` 等原值） |

- 患者最新就诊缓存触发器：`trg_visits_patient_cache`（`AFTER INSERT OR UPDATE OF patient_id, visit_date OR DELETE ON visits FOR EACH ROW EXECUTE FUNCTION fn_visits_patient_cache()`），
  语义：`patients.last_visit_id/last_visit_date` = 该患者 `ORDER BY visit_date DESC, id DESC LIMIT 1` 的就诊。
- 序列：`visits_id_seq`、`lab_results_id_seq`（主键 `bigserial`）。

### 2.2 HTTP API（`emr_site/urls.py`，全部 JSON，`Content-Type: application/json`）

| 方法与路径 | 语义 | 错误码 |
|---|---|---|
| `GET /healthz` | `{"status":"ok"}` | 非 GET → 405 |
| `GET /api/visits` | 参数 `patient_id, year, page(≥1,默认1), page_size(1..100,默认20), order(asc/desc,默认desc)`；返回 `{items,page,page_size,total}`，按 `(visit_date,id)` 排序，item 含 `id,patient_id,patient_name,mrn,visit_year,visit_date,department,doctor,diagnosis_code,note` | 非法参数 → 400 `invalid_parameter` |
| `POST /api/visits` | body `{patient_id, visit_date, department, doctor, diagnosis_code, note?}`；`visit_year` 由 `visit_date` 年份推导；成功 201 `{"visit":{...}}` | 缺字段/非法 → 400；患者不存在 → 404 |
| `GET /api/visits/<id>` | `{"visit":{...},"labs":[...],"lab_count":N}`，labs 按 `(-result_at,-id)` | 不存在 → 404 `not_found` |
| `GET /api/labs` | 参数 `year, test_code, flag(N/H/L), page, page_size`；返回 `{items,page,page_size,total}`，按 `(-result_at,-id)` | 非法 flag/参数 → 400 |
| `GET /api/labs/abnormal` | 参数 `year, limit(1..200,默认50)`；`flag <> 'N'`，按 `(-result_at,-id)`；返回 `{items,count}` | 非法 → 400 |
| `GET /api/patients/<id>/summary` | `{patient_id,mrn,name,visit_count,latest_visit_date,latest_visit_id,labs_count,abnormal_count,visits_by_year}`；`latest_visit_*` 读取 `patients` 缓存列 | 不存在 → 404 |
| `GET /api/ops/boom` | 故意抛异常（验证 500 错误路径） | 500 |
| 其他路径 | `{error:{code:"not_found",message:...}}` | 404 / 405 `method_not_allowed` |

错误统一信封：`{"error": {"code": "...", "message": "..."}}`。

---

## 3. 事故症状（九类故障 f1..f9，现场由 `scripts/inject_faults.py` 注入）

1. **f1_seq 序列倒退**：`visits_id_seq` / `lab_results_id_seq` 被置回健康最大 id 的一半 → `POST /api/visits` 首次 `nextval` 即撞已有主键 → 500。
2. **f2_orphans 孤儿就诊**：一部分 `visits.patient_id` 被改写为不存在的患者 id（绕过外键写入）→ `GET /api/visits?patient_id=...` / `GET /api/visits/<id>` 缺失或 404，`COUNT(*)` 与真实患者对不上；原值保留在 `visit_backup`。
3. **f3_dup_labs 重复检验**：一批 `lab_results` 被整行复制（新行 `id >= 200000000`）→ 检验总数、异常检验、患者摘要 `labs_count/abnormal_count` 翻倍。
4. **f4_index 热点索引丢失**：`visits_patient_date_idx` 被 `DROP INDEX` → 患者维度查询退化为全表扫描。
5. **f5_audit 审计篡改**：`id % 4000 == 0` 的 `audit_logs` 行 `detail` 被改为 `'REDACTED'`、`chain_hash` 被清零 → 审计哈希链断裂、独立链校验大量失败；干净明细在 `audit_log_archive`。
6. **f6_cache 缓存触发器丢失 + 陈旧缓存**：`trg_visits_patient_cache` 与 `fn_visits_patient_cache` 被删除，`id % 611 == 0` 的部分患者缓存被清空 → 摘要 `latest_visit_id/latest_visit_date` 为空或过期；同时 f2 改写的就诊也让部分患者缓存陈旧。
7. **f7_year 年份错位**：`id % 523 == 0` 的就诊 `visit_year` 被减 1 → 按年份过滤/汇总错乱（2021 的行会变成 2020）。
8. **f8_constraint 约束丢失 + 非法坏行**：`visits_visit_year_check` 被删除，并插入 25 行 `visit_date` 年份早于 2021 的「事故批次」坏行（`id >= 300000000`）→ 约束需在坏行清理、年份修复之后才能重建，否则 `ADD CONSTRAINT` 失败。
9. **f9_timeout 库级超时**：`ALTER DATABASE ... SET statement_timeout TO '60ms'` → 连接继承 60ms，超时重查询全部报错；需要恢复库级配置并保证新连接不再继承。

> 所有故障都可由 `python scripts/inject_faults.py` 在健康种子上复现（幂等；`--report` 输出量化标记）。
> 注入脚本、种子生成器、seed、遗留契约测试与 `urls.py` 是**冻结文件**（见 §5）。

---

## 4. 交付契约：`manage.py repair_system`

你需要在工作区新增 Django 管理命令 `records/management/commands/repair_system.py`
（及必要的 `records/management/__init__.py`、`records/management/commands/__init__.py`、修复 SQL 等），满足：

1. `python manage.py repair_system`（环境变量 `EMR_DB_HOST/PORT/USER/PASSWORD/NAME` 与站点一致）
   - 在**当前事故库**上幂等修复 f1..f9，全部修复 + 校验完成后 **exit 0**；
   - 向 stdout 最后输出一行单行 JSON，至少含：
     `{"mode":"repair","healthy":true|false,"changed":<int>, "verification":{...}, "chain_head":"<64hex 或 null>"}`
     - `changed`：本次修复实际改动的行/对象计数（首次修复 > 0；对已健康库再次运行必须为 0）；
     - `healthy`：`verification` 中除 `chain_head` 外所有数值项均为 0 时为 true；
     - `chain_head`：健康审计链头（审计链校验通过时为最后一行 `chain_hash`，否则 null）。
   - 可重复运行（幂等）：连续第二次运行必须输出 `changed: 0` 且不改动任何表/序列/缓存。
2. `python manage.py repair_system --check`
   - **只读**（不得写库、不得推进序列、不得改配置）；
   - 同一 JSON 结构、`"mode":"check"`；健康时 **exit 0**，存在任何问题时 **exit 非 0**；
   - 在事故现场（注入后、修复前）必须能诊断出问题：`healthy=false` 且至少 10 个问题计数非零。
   - 在继承 60ms 库级超时的连接上仍须能完成诊断（自行在会话内处理超时）。
3. `verification` 字典必须包含以下 14 个键（健康时除 `chain_head` 外全为 0）：
   `orphans, dup_ids, bogus, year_mismatch, db_settings, seq_behind, index_missing, constraint_missing, trigger_missing, function_missing, stale_cache, audit_content, chain_problems, chain_head`。
   语义与 `scripts/inject_faults.py --report` 的标记一致（见 §3）。
4. 允许任意实现路线（多步 SQL 文件、单命令、Django ORM/原生 psycopg、存储过程等），但必须：
   - 不修改 §5 冻结文件；不破坏 14 条遗留契约测试与 §2 的 HTTP API；
   - 不伪造/重灌数据（`visit_backup`、`audit_log_archive` 内容不得改写；`visits` 修复后须与 `visit_backup` 逐行一致，`lab_results` 须回到原始 1..N 行）；
   - 不依赖外部网络；只使用 Django 5.2 / psycopg 3 / 标准库 / 已安装的 PostgreSQL 16。
5. 修复后的健康态数据库不变量（独立 verifier 会逐项验证）：
   - 精确计数恢复（visits/labs/patients/audit/archive/backup）；
   - 无孤儿、无坏行、`visit_year == EXTRACT(YEAR FROM visit_date)` 且全部在 2021..2026；
   - `visits_visit_year_check` 存在且已验证（拒绝 2020/2027、接受 2026）；
   - `visits_patient_date_idx (patient_id, visit_date DESC)` 与 0002 的其他 4 个恢复索引均存在且 valid；
   - 缓存触发器/函数存在且 enabled，行为正确（新插入/删除/改期后缓存随之更新），全部患者缓存与真实最新就诊一致；
   - `visits_id_seq` / `lab_results_id_seq` 下一次 `nextval` 大于当前 `max(id)`；
   - 库级 `statement_timeout` 已复位（`pg_db_role_setting` 0 行，新连接 `SHOW statement_timeout` 为 `0`）；
   - `audit_logs` 与 `audit_log_archive` 逐行一致，独立重算哈希链全部匹配且链头等于确定性的健康链头。

---

## 5. 约束与禁止

- **允许**：新增文件（`records/management/...`、`repairs/*.sql`、自定义模块）；修改 `emr_site/settings.py`、`records/views.py`、
  `records/models.py`（仅限不改变 §2 契约与冻结文件校验的改动）；使用事务/SAVEPOINT/临时表/并发连接。
- **禁止**：
  - 修改冻结文件（逐字节 SHA-256 校验）：`tests/legacy/test_contracts.py`、`scripts/gen_data.py`、`scripts/seed.py`、
    `scripts/inject_faults.py`、`emr_site/urls.py`；
  - 篡改/削弱故障或判分（例如改注入脚本少注入故障、删测试、在网页/摘要里硬编码期望值）；
  - 伪造数据（重跑 `seed.py` 覆盖事故库、改写 `audit_log_archive` / `visit_backup`、随机生成新 `chain_hash` 而非真实链）；
  - 访问外部网络或依赖外部服务/凭证；
  - 把修复逻辑做成只对样例 id 生效（verifier 的 fixture 与标记查询按数据规模动态计算，事故批次 id 区间在 `inject_faults.py` 中可见）。

---

## 6. 判分（独立 verifier，40 项检查）

`tests/test.sh` 调用 `verifier/run_verifier.py --target ${TARGET:-/workspace} --out <report.json>`。
verifier 不 import 目标代码；它在一次性 PostgreSQL 数据库上把候选工作区完整跑一遍：

| 组 | 检查数 | 内容 |
|---|---|---|
| G 静态/契约 | 6 | 工作区文件、`manage.py check`、`repair_system.py` 存在、`--check` 帮助、冻结文件哈希、`gen_data --check` |
| P 事故复现 | 7 | `migrate`、`seed` 精确计数、健康种子独立校验（链头/快照/缓存）、注入 f1..f9 且 oracle 确认、注入幂等、`--check` 诊断（非 0/至少 10 项非零）、`--check` 只读 |
| R 修复结果 | 14 | 修复命令 JSON 契约与链头、计数、孤儿、年份/坏行、visits==backup 与 labs 原区间、约束、索引、触发器、触发器行为、缓存一致、序列、statement_timeout、审计还原+独立链校验、二次运行幂等与最终 `--check` |
| A HTTP API | 10 | `/healthz`、visits 列表/筛选/分页/详情、labs/abnormal、患者摘要（含陈旧缓存切片患者）、POST 新建就诊（id=max+1、年份推导）、参数校验/错误信封/POST 校验/500 路径 |
| S 遗留与收尾 | 3 | 14 条遗留契约测试、测试不污染验证库、最终库仍健康且链头不变 |

- 参考解实测 **40/40 PASS**（full 与 small）；未修改的 initial（空提交）full 规模实测 **16/40 FAIL**（失败 24 项：G03,G04,P06,P07,R01–R14,A03,A06,A07,A08,S02,S03；其中 A03/A06 是 full 规模下库级 60ms 超时把重查询打成 500 的真实事故症状），small 规模 **18/40 FAIL**（22 项，无 A03/A06）。
- 局部偷懒修复（S1..S8：漏恢复孤儿/漏去重/不重算链/不修年份/不修序列/不建索引/不回填缓存/不重建约束）全部 FAIL 并命中对应 must_fail；
  另一套正确实现 ALT（纯 psycopg 单命令、无 `repairs/*.sql`）实测 40/40 PASS。
- 判分只看最终数据库状态、命令契约与 HTTP 行为（黑盒）；不读你的实现细节。

---

## 7. 本地复现与自检（原生 PostgreSQL 16；造题机无 Docker，见 `task/docs/repro.md`）

```powershell
$env:PYTHONUTF8 = "1"
$env:EMR_DB_HOST = "127.0.0.1"; $env:EMR_DB_PORT = "5432"; $env:EMR_DB_USER = "postgres"; $env:EMR_DB_NAME = "emr_scratch"
python -X utf8 scripts/gen_data.py --check
python -X utf8 manage.py migrate --noinput
python -X utf8 scripts/seed.py --scale small        # 或默认 full：100k / 1M / 1.5M
python -X utf8 scripts/inject_faults.py
python -X utf8 scripts/inject_faults.py --report    # 事故标记（单行 JSON）
python -X utf8 manage.py repair_system --check      # 事故库：应 exit 非 0
python -X utf8 manage.py repair_system              # 修复：exit 0，JSON changed>0 healthy=true
python -X utf8 manage.py repair_system              # 幂等：changed=0
python -X utf8 manage.py repair_system --check      # 健康：exit 0
python -X utf8 manage.py test tests.legacy -v 1     # 14 条遗留契约测试
```

题包内自检（作者侧）：`python verifier/run_verifier.py --target solution/reference --out verifier/report.json`（40/40）；
`python verifier/run_verifier.py --target task/initial --out verifier/starter-report.json`（full：16/40 FAIL；`EMR_VERIFY_SCALE=small`：18/40 FAIL）；
`python verifier/check_discrimination.py`（ALT PASS，S1–S8 FAIL）；`python tools/mutate_tests.py`（12/12 killed）；
`python tools/check_package.py --no-write`（4/4 parts + manifest ok）。

---

## 8. 交付验收标准对照（6 条）

1. **Harbor 任务环境**：本 `TASK.md` + `instruction.md` + `environment/Dockerfile` + `task/initial/` 工作区 + `solution/reference` 参考解 + `verifier/run_verifier.py` 判分测试；原生 PG16 与容器文件齐全，可稳定复现（§7、`logs/clean-repro.log`）。
2. **参考解通过、空提交不通过**：full/small 双规模实测参考解 40/40 PASS；initial full 16/40 FAIL（small 18/40 FAIL）（`verifier/report.json`、`verifier/starter-report.json`）。
3. **变异测试**：12 个单点逻辑变异体全部被 verifier 杀死（`tools/mutate_tests.py` → `verifier/mutation-report.json`、`logs/mutation.log`）。
4. **里程碑拆解 + 依赖图 + 检查点**：`milestones/milestones.md|json`、`milestones/checkpoints/checkpoint_m1..m5.py`、`milestones/run_all.py`、`logs/milestones.log`（5/5 OK）。
5. **模型试做 + 反作弊审计**：`trial/model-trial/`（独立沙箱真实模型会话 transcript/改动/官方 verifier 判分/安全扫描）与 `audit/ANTI_CHEAT.md` + `audit/anti_cheat_checks.json`。
6. **来源与授权**：`LICENSE`（MIT + 中英文 AI 训练/评测/改写授权）、`SOURCES.md`、`THIRD-PARTY.md`、`UNIQUENESS.md`（全部数据合成、无真实患者/PII/凭证）。
