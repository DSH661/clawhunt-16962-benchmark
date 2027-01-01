-- repair step 06: 修复主键序列（故障 f1_seq）。
-- 序列被置回低位导致新写入主键冲突；置回 max(id)（is_called=true，下次 nextval 即 max+1）。
SELECT setval('visits_id_seq', (SELECT max(id) FROM visits), true);
SELECT setval('lab_results_id_seq', (SELECT max(id) FROM lab_results), true);
