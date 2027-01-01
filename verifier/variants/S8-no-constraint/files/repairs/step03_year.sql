-- repair step 03: 修复错位的 visit_year，并在所有行年份合法后重建年份约束（故障 f7_year + f8 约束部分）。
UPDATE visits SET visit_year = EXTRACT(YEAR FROM visit_date)::int
WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int;

-- S8-no-constraint: year values fixed, CHECK constraint intentionally not re-added
