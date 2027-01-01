# 参考解设计说明（#16962 EMR 故障诊断与恢复）

## 1. 一句话

事故是**数据库层的连环九故障**（f1..f9），应用代码（Django 5.2 + psycopg 3）健康；参考解不改业务逻辑，
只新增 `manage.py repair_system`（+ `--check`）与 `repairs/step01..step10.sql`，在一个连接上按依赖顺序
幂等执行修复、重建审计哈希链并做全量核验。

故障编号（与 `scripts/inject_faults.py` / `task/TASK.md` §3 一致）：**f1_seq、f2_orphans、f3_dup_labs、f4_index、f5_audit、f6_cache、f7_year、f8_constraint、f9_timeout**。

## 2. 九类故障 → 根因 → 修复步骤（顺序即依赖）

| 故障 | 根因/证据（oracle SQL） | 修复步骤 | 关键点 |
|---|---|---|---|
| f9_timeout | `pg_db_role_setting` 对该库 `statement_timeout=60ms`；新连接继承 | `step01_timeout.sql` | **必须最先执行**：先会话内 `SET statement_timeout=0`，再 `ALTER DATABASE {dbname} RESET statement_timeout`，否则后续重语句被 60ms 打断 |
| f8 坏行 | 25 行 `visit_date` 年份早于 2021（`id>=300000000`） | `step02_bogus.sql` | 必须**先删坏行**，否则 step03 的 `ADD CONSTRAINT` 会失败 |
| f7 + f8 约束 | `visit_year` 错位（`id%523=0` 被减 1，2021→2020）；`visits_visit_year_check` 被删 | `step03_year.sql` | 先 `UPDATE visit_year = EXTRACT(YEAR FROM visit_date)`，**再**重建 CHECK（2021..2026）并 `IF NOT EXISTS` 保证幂等 |
| f3 重复检验 | `lab_results` 行被复制，新行 `id>=200000000` | `step04_dedup.sql` | 事故批次全部落在 `id>=200000000` 区间，按区间删除精确且幂等 |
| f2 孤儿就诊 | `visits.patient_id` 被改写为不存在的 id | `step05_orphans.sql` | 从逐夜快照 `visit_backup` 按 `id` 精确回写 `patient_id`（不猜、不重灌） |
| f1_seq 序列 | 两个序列被 `setval` 到健康 max 的一半（`is_called=false`） | `step06_seq.sql` | `setval(seq, max(id), true)`：`last_value=max`、下一次 `nextval=max+1`，不再与既有主键冲突 |
| f4_index 索引 | `visits_patient_date_idx` 被 DROP | `step07_index.sql` | `CREATE INDEX IF NOT EXISTS ... (patient_id, visit_date DESC)`，与 `0002_recovery_catalog` 定义一致 |
| f6_cache 缓存 | 触发器 `trg_visits_patient_cache` 与函数 `fn_visits_patient_cache` 被删；`id%611==0` 的患者缓存被清空；f2 也造成部分患者缓存陈旧 | `step08_cache.sql` | 重建函数+触发器（与 0002 语义一致），再按 `DISTINCT ON (patient_id) ... ORDER BY visit_date DESC, id DESC` 全量回填缓存，无就诊者置 NULL |
| f5_audit 审计 | `id%4000==0` 的 `audit_logs.detail='REDACTED'`、`chain_hash` 清零 | `step09_audit.sql` + `rechain()` | 先从 `audit_log_archive` 按 `id` 回写被篡改的 `detail`；再由 `repair_system.py` 从 `sha256("emr-audit-genesis-16962-v1")` 起逐行重算链哈希，仅 UPDATE 不一致的行 |
| 统计信息 | 计划器统计陈旧 | `step10_analyze.sql` | `ANALYZE patients/visits/lab_results` |

顺序陷阱：`step02 → step03`（坏行/错位先清再建约束）；`step01` 最先；`step05 → step08`（孤儿先归位，
缓存回填才看得到真实最新就诊）；`step09 → rechain`（明细先还原，链重算才得到确定性的健康链头）。

## 3. `manage.py repair_system`

- `--check`：只读。`verify_all()` 产出的 `verification` 字典含 14 个键（13 个计数 + `chain_head`）：
  `orphans, dup_ids, bogus, year_mismatch, db_settings, seq_behind, index_missing, constraint_missing,
  trigger_missing, function_missing, stale_cache, audit_content, chain_problems, chain_head`。
  `healthy = 所有计数值 == 0`；exit 0 当且仅当 healthy。
- 修复模式：逐步执行 `repairs/stepNN.sql`，每步前后用 `markers()` 计算 `changed`（行数/对象数差），
  再 `rechain("repair")` 回写链哈希（计入 `changed` 与 `rechain_updates`），最后 `verify_all()`。
  输出单行 JSON（`mode, db, steps[{file,changed}], rechain_updates, chain_head, verification, healthy, changed, elapsed_seconds`），
  exit 0。对健康库再次运行：每步 `changed=0`、`rechain_updates=0`、`changed=0`、链头不变（幂等）。
- 连接级超时：`q1()` 每次查询前 `SET statement_timeout = 0`（同一 Django 连接上持久生效）；
  `rechain()` 用 20k 行分批 `fetchmany`，在独立游标上写回，避免大表内存占用与同游标重入。
- `stale_cache` 采用单趟 `LEFT JOIN (SELECT DISTINCT ON (patient_id) ...)`，无热点索引时也不会退化成
  患者×全表扫描。

## 4. verifier（独立黑盒，40 项）

`verifier/run_verifier.py` 不 import 目标代码（`records` / `emr_site`）；它在一次性数据库上：
复制候选工作区 → `manage.py migrate` → `scripts/seed.py` → 独立 oracle 校验健康种子（计数、快照=实时、
缓存新鲜、审计链头 == oracle 由确定性生成器独立算出的 golden head）→ `scripts/inject_faults.py`（两遍验证幂等）
→ oracle SQL 确认 f1..f9 全部在场 → `repair_system --check`（非 0/≥10 项非零/只读）→ `repair_system` →
独立校验全部不变量 → HTTP API 对 oracle 期望（含 `runserver` 动态 fixtures）→ 14 条遗留测试 → 二次修复幂等与最终链头。
分组：G 静态 6、P 事故复现 7、R 修复结果 14、A HTTP API 10、S 遗留与收尾 3。

- `verifier/oracle.py`：独立的确定性数据生成器副本（期望链头 `expected_audit_head`、样本摘要）、
  SQL 标记查询 `markers()`、独立审计链重算 `audit_chain_verify()`、API 期望 `exp_*()`、动态 fixtures、冻结文件 SHA-256。
- 断言全部是数据库状态/命令契约/HTTP 行为；没有对候选实现细节的假设（ALT 变体用完全不同的
  raw psycopg 单命令实现，同样 40/40 PASS）。

## 5. 变体与变异

- ALT（`verifier/variants/ALT`）：无 `repairs/*.sql`，单个 raw psycopg3 管理命令完成同样修复与核验，期望 PASS 40/40。
- S1..S8（捷径变体）：分别漏掉 孤儿恢复 / 去重 / 链重算 / 年份修复+约束 / 序列复位 / 索引重建 / 缓存回填 / 约束重建，
  全部 FAIL 并命中各自 `must_fail`。
- `tools/mutate_tests.py`：对参考解施加 12 个单点逻辑/契约变异（含视图层 M11/M12），verifier 全部杀死（`killed=12 alive=0`）。
