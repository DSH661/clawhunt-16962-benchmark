# #16962 EMR 医疗系统故障诊断与恢复 — Harbor 题包（B4）

> ClawHunt 订单 **#16962**（`[客户代发] B4 故障诊断与恢复·医疗 EMR·专家·#07949`）交付物。
> 一句话：在 Django 5.2 + PostgreSQL 16.10 的合成 EMR 平台上，现场被 `scripts/inject_faults.py` 注入
> 连环九故障（f1..f9，全部位于数据库数据/结构层），候选必须交付幂等的 `manage.py repair_system`（含只读 `--check`），
> 把事故库修复到健康态并通过 **40 项独立黑盒 verifier**（G6 / P7 / R14 / A10 / S3）。

## 目录结构

```
task/TASK.md                  Harbor 任务说明（背景/数据模型/API 契约/九类症状/repair_system 契约/禁止事项/判分/验收对照）
task/docs/INCIDENT.md         事故时间线、f1..f9 注入规则与实测事故标记
task/docs/BASELINE.md         基线数据规模、确定性摘要、small/full 实测记录
task/docs/repro.md            原生 PostgreSQL 16 复现与判分步骤（含 Docker 参考路径说明）
task/initial/                 事故现场工作区（= 候选起点，Django 工程 + 迁移 0001/0002 + scripts + 14 条遗留测试）
task/initial/scripts/         gen_data.py（确定性合成数据）、seed.py、inject_faults.py（九故障注入/报告）、bench.py
solution/reference/           参考解工作区 = initial + records/management/commands/repair_system.py + repairs/step01..step10.sql
solution/reference-solution.patch  在 initial 副本上 git apply 后与 solution/reference 逐字节一致
solution/DESIGN.md            故障→根因→修复映射、顺序依赖、幂等设计、verifier 设计
solution/BENCHMARKS.md        全部关键实测数字（small/full、参考解/空提交/变体/变异/耗时）
solution/solve.sh             Harbor 参考解入口（git apply reference-solution.patch）
verifier/run_verifier.py      40 项独立黑盒 verifier（不 import 目标代码）
verifier/oracle.py            独立 oracle：确定性生成器副本、SQL 标记、审计链重算、API 期望、动态 fixtures、冻结文件 SHA256
verifier/check_discrimination.py  9 变体区分度（ALT PASS；S1–S8 FAIL 命中 must_fail）
verifier/variants/            ALT（raw psycopg 替代实现）+ S1..S8（各自漏一个修复步骤的捷径变体）
verifier/report.json          参考解 40/40 PASS 报告（full 规模）
verifier/starter-report.json  空提交（task/initial）full 规模 16/40 FAIL 报告（24 项失败；small 18/40）
verifier/discrimination-report.json / mutation-report.json
tools/check_package.py        题包固定点自检（4 部分 53 项 + manifest 校验）
tools/make_manifest.py        生成 MANIFEST.sha256
tools/mutate_tests.py         12 个单点逻辑/契约变异体（全部被 verifier 杀死）
tools/run_trial.py / run_anti_cheat.py / gen_records.py   三档试做记录 / 反作弊审计 / 时间戳与 token 记录
milestones/                   里程碑拆解 + 依赖图 + 5 个检查点脚本（run_all.py → 5/5 OK）
rubric.json / rubric.md       32 项是/否判定（视觉 8 / 功能 16 / 定量 8）
trial/                        三档脚本化试做（trial.json/TRIAL.md）+ 真实独立模型试做（trial/model-trial/）
audit/                        反作弊审计报告（ANTI_CHEAT.md + anti_cheat_checks.json）
records/                      时间戳/token/轨迹记录（真实开发生成时间）
logs/                         全部原始运行日志（verifier/discrimination/mutation/trial/milestones/legacy/incident/clean-repro/check_package/anti-cheat/model-trial）
environment/Dockerfile        容器参考（造题机无 Docker，未执行；原生 PG16 路径见 task/docs/repro.md）
tests/test.sh                 判分入口（调用 verifier/run_verifier.py --target ${TARGET:-/workspace}）
LICENSE / SOURCES.md / THIRD-PARTY.md / UNIQUENESS.md    MIT + 双语 AI 训练/评测/改写授权与来源声明
```

## 关键实测结果（全部真实，详见 `solution/BENCHMARKS.md` 与 `logs/`）

| 项目 | 实测 |
|---|---|
| 参考解 `solution/reference`（官方 verifier，full 100k/1M/1.5M） | **40/40 PASS**（`verifier/report.json`、`logs/verifier-reference.log`） |
| 空提交 `task/initial`（官方 verifier，full） | **16/40 FAIL**，失败 24 项：G03,G04,P06,P07,R01–R14,A03,A06,A07,A08,S02,S03（small 规模 18/40，失败 22 项，无 A03/A06）（`logs/verifier-starter.log`） |
| 区分度（small） | ALT 40/40 PASS；S1–S8 全部 FAIL 且命中 must_fail（`verifier/discrimination-report.json`） |
| 变异测试（small） | 12/12 killed，alive=0（`verifier/mutation-report.json`） |
| small 规模参考解修复 | 首次 `changed=113`（steps 1,25,39,15,17,1,1,4,5,0；`rechain_updates=5`），二次 `changed=0`；`chain_head=e232ecd76b39d37f6894987c7663325d7d7fee997c972d3b0bcfdf2380159c23` |
| 里程碑检查点 | `MILESTONES 5/5 OK`（`logs/milestones.log`） |
| 真实独立模型试做 | 全新沙箱会话 `trial/model-trial/`（transcript/改动/官方 verifier 判分/安全扫描，结果如实记录） |
| 题包自检 | `4/4 parts present` + `manifest: ok`（`logs/check_package.log`） |

## 快速自检（题包根目录）

```bash
python tools/check_package.py            # 写 package-report.json
python tools/make_manifest.py            # 写 MANIFEST.sha256
python tools/check_package.py --no-write # 4/4 parts present + manifest: ok
```

原生 PostgreSQL 复现步骤见 `task/docs/repro.md`；Docker 文件仅作 Harbor 参考（未在造题机执行）。
全部数据为合成（固定种子 20260227），无真实患者/PII/凭证；许可见 `LICENSE`（MIT + 双语 AI 训练/评测/改写授权）。
