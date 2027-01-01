# 不重复性声明（UNIQUENESS）

- 本题为 ClawHunt **#16962**（`[客户代发] B4 故障诊断与恢复·医疗 EMR·专家·#07949`）专属题包；与队列内其他 EMR / 架构 / 性能题（如 #17039 性能与容量工程）在**题型、schema、数据模型、故障模型、检查项与变体**上均不同：
  - 本题是**故障诊断与恢复（incident response / recovery）**，不是性能/容量改造：initial 应用代码与 reference 逐字节相同（除新增修复入口），故障全部位于数据库数据/结构层。
  - 专属表与对象：`patients(last_visit_id,last_visit_date)` 冗余缓存、`visits`（CHECK `visits_visit_year_check`、`visits_patient_date_idx`）、`lab_results`（4 个恢复索引含 2 个 `flag IN ('H','L')` 部分索引）、`audit_logs`/`audit_log_archive`（SHA-256 哈希链，创世 `emr-audit-genesis-16962-v1`）、`visit_backup`、触发器 `trg_visits_patient_cache`/`fn_visits_patient_cache`。
  - 专属九类故障：f1_seq 序列倒退、f2_orphans 孤儿就诊、f3_dup_labs 重复检验（id≥200000000）、f4_index 索引丢失、f5_audit 审计篡改（id%4000==0）、f6_cache 触发器丢失+陈旧缓存（id%611==0）、f7_year 年份错位（id%523==0）、f8_constraint 约束丢失+25 行非法坏行（id≥300000000）、f9_timeout 库级 60ms statement_timeout。
  - 专属交付契约：`manage.py repair_system [--check]`，14 键 `verification` 字典、单行 JSON、幂等（二次运行 `changed=0`）、只读 `--check`。
  - 专属判分：40 项检查（G6 / P7 / R14 / A10 / S3），空提交 full 16/40 FAIL（small 18/40）；8 个捷径变体（漏孤儿恢复/漏去重/不重算链/不修年份/不复位序列/不建索引/不回填缓存/不重建约束）+ 1 个 ALT（raw psycopg 单命令，无 `repairs/*.sql`）；12 个单点变异体。
- 题包结构、代码与文档均为本单独立编写；`check_package.py` 按 16962 自身交付物定制（不复制 17039 的 56 项/分区/归档检查）。
- 无真实患者数据；无外部素材；不复制任何其他题包的代码或数据。
