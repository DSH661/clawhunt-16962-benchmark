-- repair step 07: 重建热点复合索引（故障 f4_index）。
CREATE INDEX IF NOT EXISTS visits_patient_date_idx ON visits (patient_id, visit_date DESC);
