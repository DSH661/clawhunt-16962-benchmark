-- repair step 10: 重建统计信息（供执行计划选择索引路径）。
ANALYZE patients;
ANALYZE visits;
ANALYZE lab_results;
