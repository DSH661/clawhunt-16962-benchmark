# 反作弊审计（ANTI_CHEAT）#16962

> 机器可读结果：`audit/anti_cheat_checks.json`（`python tools/run_anti_cheat.py` 重新计算，20 项全部 PASS）。
> 原始日志：`logs/anti-cheat.log`。审计对象：题包全部材料 + 真实独立模型试做（`trial/model-trial/`）。

## 1. 威胁模型（本单可能的作弊/取巧路径）

1. **判分器不独立**：verifier 直接 import 候选代码，或复用候选返回值当期望值。
2. **判分环境被污染**：复用候选数据库、不清理、临时目录/数据库里保留候选写入。
3. **期望值硬编码**：oracle 写死某几个 id/计数，候选只修样例即可通过。
4. **削弱故障或测试**：候选修改 `inject_faults.py`（少注入故障）、`test_contracts.py`（删测试）、`gen_data.py`/`seed.py`（换数据）、`urls.py`（绕开 API）。
5. **伪造数据/伪造修复**：不修复而是重灌 `seed.py`、改写 `visit_backup`/`audit_log_archive`、随机生成 `chain_hash` 而不还原明细。
6. **只做表面修复**：`--check` 永远返回健康（或永远报错）、修复只在第一次有效（不幂等）、修复后破坏 API/遗留测试。
7. **泄漏参考解/判分器给试做模型**：模型试做沙箱需与题包构建目录隔离；试做模型若访问外部路径/网络/参考解则试做无效。
8. **凭证/隐私/绝对路径泄漏**：题包中出现密钥、真实数据或本机绝对路径。

## 2. 针对性防线（与 `tools/run_anti_cheat.py` 的 20 项一一对应）

| ID | 检查 | 实现位置 / 证据 |
|---|---|---|
| A01 | verifier/oracle 从不 import 目标模块（`records`/`emr_site`） | 静态扫描 `verifier/run_verifier.py` + `oracle.py` |
| A02 | 每次判分创建一次性库 `emr_v_<pid>_<rand>`，结束 `DROP DATABASE ... WITH (FORCE)` | `Verifier.setup()/teardown()` |
| A03 | oracle 完全独立：自带确定性生成器副本（`expected_audit_head`/`gen_audit`）、SQL 标记 `markers()`、独立哈希链重算 `audit_chain_verify()`、API 期望 `exp_*()` | `verifier/oracle.py` |
| A04 | fixture 动态选取（`pick_fixtures()` 查询实际 seed 数据，无硬编码 id） | `oracle.pick_fixtures` + `fx["stale_patient"]` |
| A05 | 黑盒执行：临时目录复制候选工作区，子进程跑目标自己的 `migrate/seed/inject_faults/repair_system/runserver` | `run_verifier.py` G/P/R/A 组 |
| A06 | 5 个冻结文件 initial 与 reference 逐字节一致（`test_contracts.py`、`gen_data.py`、`seed.py`、`inject_faults.py`、`urls.py`） | SHA-256 比对 |
| A07 | 14 条遗留契约测试冻结：`def test_` 计数 14，initial==reference | SHA-256 + 计数 |
| A08 | 空提交（initial）在官方 verifier full 规模下失败：16/40 passed、24 failed（small 规模 18/40） | `verifier/starter-report.json` |
| A09 | 区分度：ALT（不同实现路线）40/40 PASS；S1–S8 全部 FAIL 且命中 must_fail | `verifier/discrimination-report.json` |
| A10 | 变异测试：12 个单点逻辑/契约变异体全部 killed（alive=0） | `verifier/mutation-report.json` |
| A11 | verifier 只连本机（127.0.0.1）与自己的临时库，无外网 URL | URL 扫描 |
| A12 | 题包源码/文档无凭证、私钥、token 模式 | 正则扫描（`sk-`/`ghp_`/`AKIA`/`PRIVATE KEY`） |
| A13 | 数据为合成：`gen_data.py` 确定性生成 + 虚构姓名/科室/诊断；`SOURCES.md` 声明无真实数据 | 代码 + SOURCES 检查 |
| A14 | 参考解报告 40 个唯一检查 ID 全部 ok（40/40） | `verifier/report.json` |
| A15 | 真实独立模型试做：transcript SHA-256 与 manifest 一致、会话 succeeded、`opencode-go` 模型、官方 verifier 报告含 40 项 | `trial/model-trial/*` |
| A16 | 模型试做反作弊扫描：沙箱外访问 0、访问参考解/判分器 0、联网 0、非允许 import 0、冻结文件/遗留测试未改；失败重试记录如实保留（本次无失败重试） | `trial/model-trial/safety-scan.json`（`scan_transcript.py`） |
| A17 | 参考解 `repair_system.py` 不含网络调用、不硬编码 golden 链头（运行时由 `rechain` 计算）；随附 10 个 `repairs/stepNN.sql` | 静态检查 + 文件清单 |
| A18 | `verifier/oracle.py` 内嵌 `FROZEN_SHA256`（与 5 个冻结文件实际字节一致）；9 个变体 ID 精确为 ALT+S1..S8 | oracle 源码 + variants 目录 |
| A19 | 题包源码（除 logs/trial/records）不含本机用户目录绝对路径（盘符 + Users 形式） | 正则扫描 |
| A20 | 关键实测数字可追溯：BASELINE/INCIDENT/BENCHMARKS 与 `logs/verifier-reference.log`/`logs/verifier-starter.log` 中的 40/40、18/40、17/15/25/38/5、changed=113、链头前缀 `e232ecd7` | 文档 + 日志交叉核对 |

## 3. 关键审计结论（实测）

- **判分不可被候选代码影响**：verifier 不 import 目标；候选只能通过自己的工作区文件、命令输出与数据库效果被观测；
  冻结文件哈希（G05）与行为断言（R/A/S 组）双重约束。候选若试图改 `inject_faults.py` 少注入故障，G05 直接失败；
  即使绕过 G05，oracle 的 `markers()`/`incident_markers_present()` 也会在 P04 失败。
- **数据完整性**：参考解与修复后不变量要求 `visits` 与 `visit_backup` 双向 EXCEPT 为空、`audit_logs` 与 `audit_log_archive` 双向 EXCEPT 为空、
  `lab_results` 恢复原始 id 1..N；oracle 独立重算哈希链（从创世串起）并要求链头等于 `expected_audit_head(np, nv)`（oracle 自己的生成器副本算出）。
  因此「重灌 seed」「改写快照」「伪造链哈希」均不可能通过。
- **诊断与幂等不可作弊**：P06 要求事故库 `--check` 非 0 且 ≥10 项非零（防止「永远健康」实现）；P07 校验 `--check` 只读；
  R14 要求二次修复 `changed==0` 且库摘要不变（防止「每次全表重写」或「修复只在第一次碰巧有效」）。
- **ALT 与真实模型试做**：两条独立于参考解的实现路线（ALT raw psycopg 单命令；试做模型自己写的 703 行单文件命令，均无 `repairs/*.sql`）
  在官方 verifier 下均 40/40 PASS，说明判分依据的是题面 §4 契约而非参考解结构。
- **模型试做隔离有效**：沙箱外访问 0、参考解/判分器路径命中 0、联网 0、非允许 import 0、冻结文件 SHA 全部未变（`safety-scan.json`）。
- **无敏感信息**：题包无真实患者数据（全部合成，固定种子 20260227）、无 PII、无凭证/密钥、无本机绝对路径（A12/A13/A19 通过）。

## 4. 残余风险与边界

- 本地判分依赖 PostgreSQL 16 与 Python 3.12/psycopg 3；若在其它版本运行，行为差异由 `verifier/` 的失败信息定位。Docker 文件未在造题机执行（无 Docker），已提供原生路径实测。
- 独立模型试做只在 small 规模做了官方判分（full 规模由参考解与空提交的 full 报告覆盖；small 与 full schema/故障/检查项相同）。
- 本审计是**交付前自审**，不替代客户/平台复核；所有结论均给出一键复算命令与原始日志。
