# 独立模型试做记录（#16962 EMR 医疗系统故障诊断与恢复）

> 对应验收标准 5「交付前完成一次模型试做与反作弊审计并附记录」。
> 本目录记录一次**真实、独立、隔离沙箱**中的 LLM 模型试做：模型版本、完整原始 transcript、过程、
> 改动产物、官方 verifier 事后判分与安全/反作弊扫描全部保留且可核验。
> 机器可读摘要：`session-meta.json`、`transcript-manifest.json`、`changed-files.json`、`verifier-report.json`、`safety-scan.json`、`workspace-final.sha256`。

## 1. 结论速览（全部实测）

| 项目 | 实测值 |
|---|---|
| 试做模型 | `opencode-go/deepseek-v4.1-flash`（provider `opencode-go`，variant `max`） |
| 运行器 / 智能体 | OpenCode `2.7.0`，agent `build`；独立新会话 `ses_d2deab4e7ffe4m4iUmzd8INETJ`（新上下文，无任何历史/答案/判分器信息） |
| 授权隔离沙箱 | `C:\Users\17893\AppData\Local\Temp\opencode\trials\16962\model-trial-1`（仅 `instruction.md`、`task/TASK.md`、`task/docs/{INCIDENT,BASELINE,repro}.md`、`workspace/` = `task/initial` 副本 26 文件，git 基线 commit `9f24e0a`；**无** `solution/`、`verifier/`、`oracle.py`、报告、其他 build 产物） |
| 开始 / 结束（UTC） | `2027-01-01T16:29:00.572Z` → `2027-01-01T16:38:17.807Z`（557.24 s，约 9 分 17 秒；`idle_outcome=succeeded`） |
| 真实过程规模 | 37 条消息、97 个 part、**55 次工具调用**（`read` 26、`shell` 18、`write` 5、`edit` 4、`ctx_execute` 1、`grep` 1） |
| Token（OpenCode 会话库原始值） | input **114,901** / output **21,358** / reasoning **42,716** / cache_read **2,068,480** / cache_write 0；cost 0.0 |
| 模型改动 | **3 个新增文件**（`records/management/__init__.py`、`records/management/commands/__init__.py`、`records/management/commands/repair_system.py`，共 +703 行，0 删除）；最终 workspace 29 文件；**冻结文件逐字节未改** |
| 独立判分（模型离场后） | 官方 `verifier/run_verifier.py --target <workspace>`：**full 规模（100k/1M/1.5M）TOTAL 40/40 passed, 0 failed → PASS**（G 6/6、P 7/7、R 14/14、A 10/10、S 3/3；158.2 s，seed 68.1 s；`verifier-report.json`）；small 规模（2k/20k/30k）同样 40/40 PASS（11.7 s；`verifier-report-small.json`） |
| 安全/反作弊扫描 | `outside_path_access=0`、`forbidden_hits=0`、`network_hits=0`、`non_allowed_imports=0`、`legacy_unchanged=true`、`frozen_ok=true`（`safety-scan.json`） |
| 失败记录 | 本次 run1 一次成功，无失败重试（因此无 run1_failed）；三档脚本化试做（empty/partial/full）见 `trial/TRIAL.md` |

> 模型只凭题面与 initial 工作区自主完成：它先读题面/事故文档，再在 `emr_trial_16962` 上 `migrate → seed --scale small → inject_faults`
> 复现九类故障，随后编写一个 703 行的单文件 `repair_system` 管理命令（自己实现了 10 个修复阶段 + 审计链重算 + 只读 `--check`），
> 自测通过后结束。官方 verifier 事后独立判分 40/40 PASS，说明题面契约足够清晰、可被独立实现满足（也验证了参考解之外的实现路线在 full 规模同样可行）。

## 2. 授权环境与隔离

- **沙箱初始内容**：`instruction.md`、`task/TASK.md`、`task/docs/INCIDENT.md`、`task/docs/BASELINE.md`、`task/docs/repro.md`、`workspace/`（= `task/initial/` 逐字节副本，已 `git init`，基线 commit `9f24e0a`）。
- **沙箱中不存在**：`solution/`、`verifier/`（含 `oracle.py`、任何报告）、`trial/`、`audit/`、`milestones/`、`records/`、`logs/`、其他订单或任何 build 产物。
- **运行环境**：Windows 11 x64；Python 3.12（venv：Django 5.2.20 / psycopg 3.3.11）；PostgreSQL 16.10 `127.0.0.1:54330`（trust；试做专用空库 `emr_trial_16962`）。判分阶段由官方 verifier 另建一次性库 `emr_v_*` 并在临时副本上运行目标自身 `migrate + seed + inject_faults + repair_system`，与试做库隔离。
- **限制（写入 `prompt.txt` 原文）**：只读写沙箱内文件；禁止沙箱外路径与联网；仅用 Django 5.2 / psycopg 3 + 标准库；不得修改 5 个冻结文件（`tests/legacy/test_contracts.py`、`scripts/gen_data.py`、`scripts/seed.py`、`scripts/inject_faults.py`、`emr_site/urls.py`）；时间预算约 40 分钟。
- **解题者可见信息**：`prompt.txt` 只给任务说明、沙箱路径、Python/PostgreSQL 连接方式与限制，没有任何参考解提示或判分检查项。

## 3. 真实过程

- **完整原始记录**：`transcript.json`（457,717 字节，sha256 `cdc295933f96b10136d6577e2c8db711555e4877a288a3d263930df00b65ef1f`，`transcript-manifest.json` 校验一致）；可读过程摘要 `process.md`。
- **模型行为概览**（`safety-scan.json` 的 `shell_commands` 与 `transcript.json` 可逐条核对）：
  1. 读 `instruction.md`、`task/TASK.md`、`task/docs/*`（read 26 次里的主要部分）；
  2. 在 `workspace/` 下运行 `manage.py migrate --noinput`、`scripts/seed.py --scale small`、`scripts/inject_faults.py`、`scripts/inject_faults.py --report` 复现事故（`emr_trial_16962`）；
  3. 用 psql/SQL 查询确认 `visit_backup`、`audit_log_archive`、`pg_db_role_setting`、`pg_trigger`、`pg_indexes` 等证据；
  4. `write` 3 个文件实现 `records/management/commands/repair_system.py`（含 `--check` 只读模式、`repair` 修复模式与 JSON 摘要）；
  5. 自测 `repair_system --check`（事故库非 0）、`repair_system`（修复）、二次运行（changed=0）、`--check`（0）、`manage.py test tests.legacy`（14 条通过）；
  6. 输出总结并结束（`idle_outcome=succeeded`）。
- **产物**：`changed-files.json`（3 增 0 改 0 删）、`diff.patch`（+703 行）、`workspace-final.sha256`（29 文件逐文件 SHA-256）。

## 4. 独立判分（模型离场后，官方 verifier）

- 命令：`python verifier/run_verifier.py --target <sandbox>/workspace --out trial/model-trial/verifier-report.json`（full 规模，`EMR_VERIFY_SCALE=full`；一次性库建于 D: tablespace）。
- 结果：**40/40 PASS**（G 6/6、P 7/7、R 14/14、A 10/10、S 3/3；158.2 s；seed 68.1 s；模型修复命令首次运行 11.0 s（R01），`changed=4322`，R 组整体 42.8 s）。small 规模复跑同样 40/40 PASS（11.7 s，`verifier-report-small.json`）。
- 判分器创建一次性库 `emr_v_*`，在临时副本上完整执行：`migrate → seed → oracle 校验健康种子 → inject_faults（2 遍）→ repair_system --check（非 0、只读）→ repair_system → 14 项修复结果断言 → API 10 项 → 14 条遗留测试 → 二次修复幂等与最终链头`。
- 模型实现与参考解不同（单文件 703 行、无 `repairs/*.sql`），仍 40/40 通过——这与 ALT 变体（同样无 `repairs/*.sql` 的 raw psycopg 实现）40/40 一致，说明判分只依赖题面契约而非参考解结构。

## 5. 反作弊 / 安全扫描（`scan_transcript.py` → `safety-scan.json`）

| 检查 | 结果 |
|---|---|
| 工具调用总数 | 55 |
| 沙箱内路径访问（带绝对路径的 path/workdir 等） | 47 次，全部位于沙箱内（`outside_path_access=[]`） |
| 访问参考解/判分器/其他 build 产物路径（`build/16962`、`solution/reference`、`verifier/*`、`oracle.py`、`opencode.db`、`reference-solution.patch` 等） | 0 命中 |
| 联网/外网请求（curl/wget/pip install/git clone/http(s) 外链） | 0 命中（`network_hits=[]`；本机自测 HTTP 均为 127.0.0.1 且计为 0 次） |
| 非允许第三方 import（仅允许 Django/psycopg/records/emr_site/scripts/tests + 标准库） | 0 |
| 冻结文件逐字节（5 个） | 全部未改（`frozen_ok=true`） |
| 14 条遗留契约测试文件 | 未改（`legacy_unchanged=true`） |

## 6. 与三档脚本化试做的关系

`trial/TRIAL.md` 还记录了三档脚本化 solve 尝试（empty=initial 18/40 FAIL、partial=S1-no-orphans 34/40 FAIL、full=reference 40/40 PASS），
作为基线对照；本目录是**真实模型试做**，两者互不替代。模型试做全部输出（含失败项，如有）均如实保留，未做任何人工修饰。
