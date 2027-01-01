-- repair step 04: 删除重复检验结果（故障 f3_dup_labs）。
-- 事故导入批次的重复行全部落在 id >= 200000000 区间；
-- 按业务键 (visit_id, test_code, result_at, value_num, unit, flag) 保留原始行（id 较小）。
DELETE FROM lab_results WHERE id >= 200000000;
