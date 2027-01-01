-- repair step 02: 删除事故批次坏行（故障 f8_constraint 的坏行部分）。
-- 坏行判定：visit_date 年份早于 2021（健康数据全部为 2021..2026）。
-- 注意 f7_year 产生的错位行(visit_year-1)其 visit_date 仍为正常年份，不会被误删；
-- 约束重建在 step03 修复年份后执行，避免错位行违反 CHECK 导致 ALTER 失败。
DELETE FROM visits WHERE EXTRACT(YEAR FROM visit_date)::int < 2021;
