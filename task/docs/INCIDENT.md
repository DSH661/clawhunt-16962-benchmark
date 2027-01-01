# 事故记录 INCIDENT（#16962）

## 1. 时间线（合成故事）

| 时间 | 事件 |
|---|---|
| 2026-12-31 23:40 | 夜间 ETL 批次 `incident-batch` 上线（导入 25 行历史补录就诊，`visit_date` 年份 1899..1923，`id` 从 300000001 起）。 |
| 23:52 | 运维为「提速」在库级执行 `ALTER DATABASE ... SET statement_timeout TO '60ms'`；同一窗口还误删了热点索引 `visits_patient_date_idx` 与患者缓存触发器/函数。 |
| 2026-12-31 23:58 | 监控报警：`POST /api/visits` 500（`duplicate key value violates unique constraint "visits_pkey"`）、`GET /api/visits/<id>` 404 增多、`/api/labs/abnormal` 计数翻倍、`/api/patients/<id>/summary` 的 `latest_visit_*` 为空或过期、审计链校验失败、按年份过滤结果异常。 |
| 2027-01-01 00:05 | 值班 SRE 确认：应用代码最近 30 天无发布；问题全部在数据库层。逐夜快照 `visit_backup`、`audit_log_archive` 完好。 |
| 2027-01-01 00:10 | 启动恢复：要求交付可重复执行的 `manage.py repair_system`（含只读 `--check`），在事故库上幂等修复并通过黑盒验收。 |

## 2. 九类故障与可观测症状（f1..f9）

| 编号 | 注入位置（`scripts/inject_faults.py`） | 可观测症状 |
|---|---|---|
| f1_seq | `visits_id_seq`、`lab_results_id_seq` → `setval(..., 健康max(id)//2, false)` | `POST /api/visits` 返回 500；`pg_sequences.last_value` 为 NULL（is_called=false） |
| f2_orphans | `mod(id, 877)=0` 且存在检验的就诊：`patient_id := 99000000 + mod(id, 50000)`（`session_replication_role=replica` 绕过外键） | 孤儿就诊无法 JOIN 到患者（详情 404、列表缺失）；计数异常；`visit_backup` 留原值 |
| f3_dup_labs | `mod(id, 1913)=0` 的检验行整行复制，新行 `id >= 200000000` | `lab_results` 计数、异常检验、摘要 `labs_count/abnormal_count` 偏大；业务键重复 |
| f4_index | `DROP INDEX visits_patient_date_idx` | 患者维度查询退化为 Seq Scan |
| f5_audit | `mod(id, 4000)=0` 的 `audit_logs`：`detail='REDACTED'`、`chain_hash=repeat('0',64)` | 审计明细被抹除、哈希链断裂；`audit_log_archive` 留干净副本 |
| f6_cache | DROP 触发器 `trg_visits_patient_cache` 与函数 `fn_visits_patient_cache`；`mod(id, 611)=0` 的患者缓存清空 | 摘要 `latest_visit_id/latest_visit_date` 为 null 或过期；触发器缺失 |
| f7_year | `mod(id, 523)=0` 的就诊 `visit_year := visit_year - 1` | `visit_year <> EXTRACT(YEAR FROM visit_date)`；按年过滤/汇总错位 |
| f8_constraint | DROP `visits_visit_year_check`；插入 25 行 `visit_date` 早于 2021 的坏行（`id >= 300000000`） | 约束缺失；年份越界行存在；直接 `ADD CONSTRAINT` 会失败 |
| f9_timeout | `ALTER DATABASE <db> SET statement_timeout TO '60ms'` | 新连接继承 60ms，重查询超时；`pg_db_role_setting` 出现该库记录 |

## 3. 实测事故标记（本机 PostgreSQL 16.10）

`scripts/seed.py --scale small`（2,000 / 20,000 / 30,000）后执行 `scripts/inject_faults.py --report` 的真实输出（单行 JSON 的 `markers`）：

```json
{"seq_visits": 9999, "max_visit_id": 300000025, "orphans": 17, "dup_labs": 15, "has_index": 0,
 "audit_tampered": 5, "audit_tamper_slice": 5, "has_trigger": 0, "has_function": 0,
 "stale_cache": 3, "year_mismatch": 38, "has_constraint": 0, "bogus_rows": 25,
 "db_settings": 1, "visits": 20025, "labs": 30015}
```

（`seq_visits` 为有效序列位置：is_called=false 时 `last_value-1`。全量 100k/1M/1.5M 实测：`orphans=881 dup_labs=784 bogus=25 year_mismatch=1912 stale_cache=243 db_settings=1 has_index=0 has_constraint=0 has_trigger=0 has_function=0 audit_tampered=275/275`，见 `BASELINE.md` §5 与 `logs/verifier-reference.log`。）

注入是幂等的：第二次运行输出 `inject_faults: nothing-new (already broken)` 且 `injected: []`。
注入后健康种子校验（`repair_system --check` 参考输出，small）：

```json
{"orphans": 17, "dup_ids": 15, "bogus": 25, "year_mismatch": 38, "db_settings": 1, "seq_behind": 1,
 "index_missing": 1, "constraint_missing": 1, "trigger_missing": 1, "function_missing": 1,
 "stale_cache": 6, "audit_content": 5, "chain_problems": 18001, "chain_head": null}
```

（`stale_cache` 6 = f6 清空的 3 人 + f2 改写就诊导致缓存陈旧的 3 人；`chain_problems` 18001 = 被清零的 5 行 + 其后 17996 行因前序哈希变化而失配 + 1 处 `prev` 从 genesis 起算的错位。）

## 4. 关键线索（诊断提示）

- `visit_backup` 与 `visits` 同源（相同列、相同 `id`）：`SELECT count(*) FROM visits v JOIN visit_backup b ON b.id=v.id AND b.patient_id<>v.patient_id` 直接给出孤儿/被改写行数，并给出应恢复的原值。
- `audit_log_archive` 与 `audit_logs` 同源：被篡改的 `detail` 可从 archive 按 `id` 原样回写；哈希链创世串 `emr-audit-genesis-16962-v1`，公式 `sha256(prev|object_type|object_id|action|detail)`（十六进制小写，直接拼字符串）。
- `patients.last_visit_id/last_visit_date` 正确值 = `SELECT id, visit_date FROM visits WHERE patient_id=p.id ORDER BY visit_date DESC, id DESC LIMIT 1`（无就诊则 NULL）。
- 序列是否「落后」：有效序列位置（`CASE WHEN is_called THEN last_value ELSE last_value-1 END`）`< max(id)` 即有主键冲突风险；恢复为 `setval(seq, max(id), true)`。
- 库级超时：`pg_db_role_setting`（`setrole=0`）里该库的记录需要 `ALTER DATABASE <db> RESET statement_timeout`；当前会话需先 `SET statement_timeout = 0`，且该 `ALTER DATABASE` 不能在事务块里执行。
- `visits` 修复完成后应与 `visit_backup` 逐行一致；`lab_results` 应恢复为 `id` 1..N（N=原检验数）。
