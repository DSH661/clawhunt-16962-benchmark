# Token / 规模记录（tokens）

## 1. 题包产物规模（chars/4 估算，标记为估算）

| 范围 | 字符数 | ≈tokens (char/4) |
|---|---:|---:|
| task docs (TASK.md + docs/) | 25541 | 6385 |
| initial workspace (code + migrations + scripts + tests) | 62388 | 15597 |
| reference solution (code + repairs + DESIGN + BENCHMARKS) | 86031 | 21508 |
| verifier (run_verifier + oracle + check_discrimination + variants) | 92936 | 23234 |
| package docs / rubric / milestones / trial / audit / records | 616612 | 154153 |
| raw logs (logs/) | 0 | 0 |
| **合计** | **883508** | **220877** |

## 2. 真实 LLM 会话 token（OpenCode 会话库原始值）
- **model_trial**：session `ses_d2deab4e7ffe4m4iUmzd8INETJ`；tokens={'input': 114901, 'output': 21358, 'reasoning': 42716, 'cache_read': 2068480, 'cache_write': 0}；cost=0.0；messages=37；tools={'read': 26, 'ctx_execute': 1, 'shell': 18, 'grep': 1, 'write': 5, 'edit': 4}
- **build session** `ses_d2e0d05edffeHJv15sW9bEjlg5`（W4-16962-b build，None）：tokens={'input': 205675, 'output': 169661, 'reasoning': 74974, 'cache_read': 49086208, 'cache_write': 0}；cost=0.0；created=2027-01-01T15:51:31Z；updated=2027-01-01T16:56:56Z
- **build_session**：session `ses_d2e0d05edffeHJv15sW9bEjlg5`；tokens={'input': 205675, 'output': 169661, 'reasoning': 74974, 'cache_read': 49086208, 'cache_write': 0}；cost=0.0；messages=None；tools=None
- **build sessions 合计 tokens**：{'input': 205675, 'output': 169661, 'reasoning': 74974, 'cache_read': 49086208, 'cache_write': 0}

> 说明：真实独立模型试做的 token 取自 `trial/model-trial/session-meta.json`（会话库原值）；本构建会话 token 取自会话库（若可用）。其余为 chars/4 粗估。
