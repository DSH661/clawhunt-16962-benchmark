# Rubric（#16962 EMR 故障诊断与恢复）

> 32 项是/否（yes/no）判定项，覆盖 视觉（8）/ 功能（16）/ 定量（8）——每项给出判定标准、方法与证据路径。

## 视觉（8 项）

| ID | 判定标准（是/否） | 判定方法 | 证据 |
|---|---|---|---|
| V01 | `manage.py repair_system --check` 在事故库 stdout 末行为可解析单行 JSON，含 mode/healthy/verification | 实跑命令并 json.loads 末行 | verifier/report.json#P06 |
| V02 | `repair_system` 修复输出含 mode/healthy/changed/verification/chain_head 五键且字段类型正确 | 实跑命令解析末行 JSON | verifier/report.json#R01 |
| V03 | verification 字典含 14 个约定键（13 计数 + chain_head），健康时 13 个计数全为 0、chain_head 为 64 位十六进制 | verifier 读取并逐键断言 | verifier/report.json#R01/R14 |
| V04 | HTTP 错误统一信封 {error:{code,message}}；400/404/405 状态码与 code 对应（invalid_parameter/not_found/method_not_allowed） | 黑盒 HTTP 调用逐例比对 | verifier/report.json#A09 |
| V05 | 列表响应字段完整：{items,page,page_size,total}，VisitItem 10 字段、LabItem 9 字段，按契约排序 | 与 oracle 期望 JSON 全等比较 | verifier/report.json#A02/A04/A05 |
| V06 | TASK.md / INCIDENT.md / BASELINE.md / repro.md / DESIGN.md 为可读中文文档且含实测数字与可复制命令 | 文档长度与关键词检查 + 人工复核 | task/TASK.md; solution/DESIGN.md |
| V07 | logs/ 下原始日志非空、包含与报告一致的关键行（40/40、16/40、ALL OK、killed=12、5/5、4/4） | check_package.py 检查日志字符串 | logs/*.log |
| V08 | rubric.md / milestones.md / trial 文档表格清晰、结论先行、失败项如实列出 | 人工复核 + 长度检查 | rubric.md; milestones/milestones.md; trial/TRIAL.md |

## 功能（16 项）

| ID | 判定标准（是/否） | 判定方法 | 证据 |
|---|---|---|---|
| F01 | 全新空库 `manage.py migrate --noinput` 成功应用 records.0001_initial 与 0002_recovery_catalog | verifier P01 实跑 | verifier/report.json#P01 |
| F02 | `scripts/seed.py` 填充六表精确行数（patients/visits/labs/audit/archive/backup） | verifier P02 SQL count | verifier/report.json#P02 |
| F03 | 健康种子独立校验：审计链头 == oracle golden、visit_backup==visits、audit_log_archive==audit_logs、缓存全部新鲜 | verifier P03 独立 SQL + oracle 生成器 | verifier/oracle.py; verifier/report.json#P03 |
| F04 | `scripts/inject_faults.py` 注入 f1..f9 且 oracle SQL 确认九类故障标记全部在场 | verifier P04 | verifier/report.json#P04 |
| F05 | `scripts/inject_faults.py` 第二次运行幂等（injected=[] 且标记不变） | verifier P05 | verifier/report.json#P05 |
| F06 | 事故库上 `repair_system --check` 退出非 0、healthy=false、至少 10 个问题计数非零 | verifier P06 | verifier/report.json#P06 |
| F07 | `repair_system --check` 为只读：表内容摘要与故障标记在调用前后完全一致 | verifier P07 table_digest 比对 | verifier/report.json#P07 |
| F08 | 参考解 `repair_system` 退出 0、JSON healthy=true、changed>0、verification 全 0、chain_head == oracle golden | verifier R01 | verifier/report.json#R01 |
| F09 | 修复后计数恢复、无孤儿就诊、无坏行、visit_year == 年份(visit_date) 且全部在 2021..2026 | verifier R02/R03/R04 独立 SQL | verifier/report.json#R02-R04 |
| F10 | 修复后 visits 与 visit_backup 双向逐行一致；lab_results 恢复为原始 id 1..N 且无业务键重复 | verifier R05 | verifier/report.json#R05 |
| F11 | visits_visit_year_check 存在且已验证并拒绝 2020/2027；visits_patient_date_idx (patient_id, visit_date DESC) 与其余 4 个恢复索引存在且 valid；缓存触发器/函数存在且 enabled | verifier R06/R07/R08（含事务内行为插入） | verifier/report.json#R06-R08 |
| F12 | 触发器行为正确（新插入/改期/删除后缓存随之更新）；全部患者缓存一致；序列下一次 nextval > max(id)；库级 statement_timeout 复位且新连接 SHOW 为 0 | verifier R09/R10/R11/R12 | verifier/report.json#R09-R12 |
| F13 | audit_logs 与 audit_log_archive 逐行一致、独立重算哈希链 0 失配且链头 == golden；二次运行 changed=0 且库摘要不变；最终 --check exit 0 | verifier R13/R14 | verifier/report.json#R13/R14 |
| F14 | HTTP API 全契约（healthz/visits/详情/labs/abnormal/摘要/POST/校验/500）与 14 条遗留契约测试通过；冻结文件逐字节未改 | verifier A01-A10/S01-S03/G05 | verifier/report.json#A/S/G |
| F15 | 工作区提供 records/management/commands/repair_system.py，`--help` 退出 0 且文档含 --check；`manage.py check` 与 `gen_data.py --check` 通过 | verifier G02/G03/G04/G06 | verifier/report.json#G |
| F16 | 修复实现不依赖对样例 id 的硬编码：oracle fixture 动态选取，ALT（完全不同的 raw psycopg 实现）同样 40/40 PASS | check_discrimination ALT 结果 | verifier/discrimination-report.json#ALT |

## 定量（8 项）

| ID | 判定标准（是/否） | 判定方法 | 证据 |
|---|---|---|---|
| Q01 | 参考解在官方 verifier 下 40/40 PASS（0 failed） | 运行 verifier/run_verifier.py --target solution/reference | verifier/report.json |
| Q02 | 空提交（task/initial）full 规模 40 项中恰好 16 通过 / 24 失败（small 规模 18 通过 / 22 失败），失败 ID 集合与设计一致 | 运行 verifier --target task/initial | verifier/starter-report.json |
| Q03 | 区分度：9 个变体中 ALT 40/40 PASS、S1–S8 全部 FAIL 且每个命中全部 must_fail 检查 | 运行 verifier/check_discrimination.py | verifier/discrimination-report.json |
| Q04 | 变异测试：12 个单点逻辑/契约变异体 killed=12、alive=0 | 运行 tools/mutate_tests.py | verifier/mutation-report.json |
| Q05 | small 规模（2k/20k/30k）事故标记为 orphans=17、dup_labs=15、bogus=25、year_mismatch=38、audit_tampered=5/5、stale_cache=3；参考解首次 changed=113、rechain_updates=5、二次 changed=0 | logs/incident-repro.log + task/docs/BASELINE.md | logs/incident-repro.log |
| Q06 | 全量规模（100k/1M/1.5M）seed/inject/repair/verifier 实测数字真实记录，参考解 full 规模 PASS | logs/verifier-reference.log + logs/incident-repro.log | logs/verifier-reference.log |
| Q07 | 里程碑检查点 5/5 OK，check_package 4/4 parts present 且 manifest ok | milestones/run_all.py 与 tools/check_package.py --no-write | logs/milestones.log; logs/check_package.log |
| Q08 | 交付前完成真实独立模型试做（全新沙箱会话、只给题面+initial、官方 verifier 判分）与反作弊审计，记录完整 | trial/model-trial/* 与 audit/anti_cheat_checks.json | trial/model-trial/README.md; audit/ANTI_CHEAT.md |

## 判定口径
- 每项只有「是/否」两态；证据文件存在且内容与描述一致 = 是。
- 参考解：32/32 项为「是」；空提交（initial）：F03 之后均为「否」（功能与定量项失败，视觉文档项按题包本身判定）。
