-- repair step 05: 恢复孤儿就诊的 patient_id（故障 f2_orphans）。
-- 逐夜快照 visit_backup 保留事故前完整行；按 id 精确回写被改写行的 patient_id。
UPDATE visits v SET patient_id = b.patient_id
FROM visit_backup b
WHERE v.id = b.id AND v.patient_id <> b.patient_id;
