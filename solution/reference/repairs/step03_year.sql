-- repair step 03: 修复错位的 visit_year，并在所有行年份合法后重建年份约束（故障 f7_year + f8 约束部分）。
UPDATE visits SET visit_year = EXTRACT(YEAR FROM visit_date)::int
WHERE visit_year <> EXTRACT(YEAR FROM visit_date)::int;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'visits_visit_year_check') THEN
        ALTER TABLE visits ADD CONSTRAINT visits_visit_year_check
            CHECK (visit_year >= 2021 AND visit_year <= 2026);
    END IF;
END $$;
