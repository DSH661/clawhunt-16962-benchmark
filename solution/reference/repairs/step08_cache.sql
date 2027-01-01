-- repair step 08: 重建患者缓存触发器并回填缓存（故障 f6_cache）。
CREATE OR REPLACE FUNCTION fn_visits_patient_cache() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        UPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date
        FROM (SELECT id, visit_date FROM visits WHERE patient_id = OLD.patient_id
              ORDER BY visit_date DESC, id DESC LIMIT 1) v
        WHERE p.id = OLD.patient_id;
        UPDATE patients p SET last_visit_id = NULL, last_visit_date = NULL
        WHERE p.id = OLD.patient_id
          AND NOT EXISTS (SELECT 1 FROM visits WHERE patient_id = OLD.patient_id);
    ELSE
        UPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date
        FROM (SELECT id, visit_date FROM visits WHERE patient_id = NEW.patient_id
              ORDER BY visit_date DESC, id DESC LIMIT 1) v
        WHERE p.id = NEW.patient_id;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_visits_patient_cache ON visits;
CREATE TRIGGER trg_visits_patient_cache
AFTER INSERT OR UPDATE OF patient_id, visit_date OR DELETE ON visits
FOR EACH ROW EXECUTE FUNCTION fn_visits_patient_cache();

-- 回填全部患者缓存（与触发器语义一致的取最新规则）。
UPDATE patients p SET last_visit_id = v.id, last_visit_date = v.visit_date
FROM (SELECT DISTINCT ON (patient_id) patient_id, id, visit_date
      FROM visits ORDER BY patient_id, visit_date DESC, id DESC) v
WHERE v.patient_id = p.id;
UPDATE patients p SET last_visit_id = NULL, last_visit_date = NULL
WHERE NOT EXISTS (SELECT 1 FROM visits v WHERE v.patient_id = p.id);
