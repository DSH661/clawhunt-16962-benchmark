# 里程碑拆解与检查点（#16962 EMR 故障诊断与恢复）

> 运行：`python milestones/run_all.py` → 逐行 JSON + `MILESTONES 5/5 OK`（实测记录见 `logs/milestones.log`）。
> 每个检查点在**独立一次性数据库** `emr_ckpt_m<N>_<pid>` 上实跑（small 规模，约 45 秒完成全部 5 个），结束即 DROP。

## 依赖图（子任务 DAG）

```mermaid
graph LR
  M1["M1 事故复现与基线契约"] --> M2["M2 参考解修复与幂等不变量"]
  M2 --> M3["M3 独立 verifier + 区分度 + 变异测试"]
  M2 --> M4["M4 文档 / 来源授权 / 记录 / 反作弊审计 / 模型试做"]
  M1 --> M5["M5 端到端复验 + 参考补丁逐字节一致"]
  M2 --> M5
  M3 --> M5
  M4 --> M5
```

## 里程碑与检查点

| ID | 里程碑 | 依赖 | 检查点脚本 | 交付物 | 通过条件（实测） |
|---|---|---|---|---|---|
| M1 | 事故复现与基线契约 | — | `checkpoints/checkpoint_m1.py` | `task/TASK.md`、`task/docs/{INCIDENT,BASELINE,repro}.md`、`task/initial/` | 空库 migrate 成功；small seed 精确 2,000/20,000/30,000（audit 22,000、backup 20,000）；inject 后 oracle 确认 f1..f9 全部在场；`gen_data --check` OK；14 条遗留契约测试通过 |
| M2 | 参考解修复与幂等不变量 | M1 | `checkpoints/checkpoint_m2.py` | `solution/reference/{repair_system.py, repairs/step01..10.sql}`、`reference-solution.patch`、`DESIGN.md`、`BENCHMARKS.md` | 事故库 `repair_system`：healthy=true、changed>0、verification 全 0、chain_head == oracle golden；二次运行 changed=0；`--check` exit 0；fault_free 且 visits==visit_backup |
| M3 | 独立 verifier / 区分度 / 变异 | M2 | `checkpoints/checkpoint_m3.py` | `verifier/{run_verifier.py, oracle.py, check_discrimination.py, variants/*}`、4 份报告、`tools/mutate_tests.py` | reference 40/40（full）；initial starter-report full 16/40（失败集合精确 24 项；small 18/40）；ALT 40/40 PASS；S1–S8 全部 FAIL 且命中 must_fail；12 变异体 killed=12 alive=0 |
| M4 | 文档 / 来源 / 记录 / 审计 / 试做 | M2 | `checkpoints/checkpoint_m4.py` | `README.md`、`instruction.md`、`task.toml`、`rubric.*`(32 项)、`LICENSE`、`SOURCES/THIRD-PARTY/UNIQUENESS.md`、`records/*`、`audit/*`、`trial/*`、`logs/*` | 文档关键词/长度达标；MIT+双语 AI 授权；32 项 rubric 覆盖 视觉/功能/定量；11 份日志非空；真实独立模型试做记录完整；反作弊审计全过 |
| M5 | 端到端复验 + 补丁逐字节 | M1,M2,M3,M4 | `checkpoints/checkpoint_m5.py` | `solution/reference-solution.patch`、`logs/milestones.log`、`logs/clean-repro.log` | 全新进程重跑 verifier：reference 40/40、initial 18/40；`reference-solution.patch` 在 initial 副本上 `git apply` 后与 `solution/reference` 逐字节一致 |

## 各里程碑实测记录（small 规模；full 规模见 `logs/verifier-reference.log` 与 `solution/BENCHMARKS.md`）

- M1：seed small `patients=2000 visits=20000 labs=30000 audit=22000 backup=20000`；事故标记 `orphans=17 dup_labs=15 bogus=25 year_mismatch=38 audit_tampered=5/5 stale_cache=3 db_settings=1 has_index=0 has_constraint=0 has_trigger=0 has_function=0`；`Ran 14 tests ... OK`。
- M2：首次修复 `changed=113`（steps 1,25,39,15,17,1,1,4,5,0；`rechain_updates=5`），`chain_head=e232ecd76b39d37f6894987c7663325d7d7fee997c972d3b0bcfdf2380159c23`；二次 `changed=0`；`--check` exit 0。
- M3：reference 40/40（full）、initial full 16/40（small 18/40）、ALT 40/40、S1–S8 FAIL、mutation 12/12 killed（详见 `verifier/*.json`）。
- M4：docs/provenance/rubric/records/audit/trial/logs 全部就绪（详见 `audit/anti_cheat_checks.json`、`trial/TRIAL.md`）。
- M5：fresh small verifier 重跑 40/40 与 18/40；patch apply 后与 reference 逐字节一致（0 diff）；full 规模见 `logs/verifier-reference.log` / `logs/verifier-starter.log`。
