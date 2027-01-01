-- repair step 01: 恢复库级 statement_timeout（故障 f9_timeout）。
-- 注意：当前会话在连接时已继承 60ms 上限，必须先在本会话 SET 再 RESET 库级配置；
-- 本步必须最先执行，否则后续任何重语句都会被 60ms 上限打断。
SET statement_timeout = 0;
ALTER DATABASE {dbname} RESET statement_timeout;
