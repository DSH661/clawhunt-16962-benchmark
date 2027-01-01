-- repair step 09: 恢复被篡改的审计行内容（故障 f5_audit，链重建由 repair_system 内部步骤完成）。
-- audit_log_archive 是事故前逐夜快照：按 id 精确回写被篡改行的 detail。
UPDATE audit_logs a SET detail = ar.detail
FROM audit_log_archive ar
WHERE a.id = ar.id AND a.detail <> ar.detail;
