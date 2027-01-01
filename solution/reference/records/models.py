"""EMR 核心模型（#16962 故障诊断与恢复：健康 schema 基线）。

`task/initial` 与 `solution/reference` 的应用代码完全一致——本任务的故障全部位于
「数据与数据库结构」层面：由 `scripts/inject_faults.py` 在健康数据上注入九类故障，
参考解通过 repair SQL + `manage.py repair_system` 恢复。参见 task/docs/INCIDENT.md。
"""
from django.db import models


class Patient(models.Model):
    mrn = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=80)
    gender = models.CharField(max_length=8, default="U")
    birth_year = models.IntegerField(default=1980)
    created_at = models.DateTimeField(auto_now_add=True)
    # 冗余缓存列：由 visits 上的触发器 fn_visits_patient_cache / trg_visits_patient_cache 维护。
    # 故障 F6 会删除该触发器并制造陈旧缓存；参考解将重建触发器并回填缓存。
    last_visit_id = models.BigIntegerField(null=True, blank=True)
    last_visit_date = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "patients"


class Visit(models.Model):
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, db_column="patient_id", related_name="visits")
    visit_year = models.IntegerField()
    visit_date = models.DateField()
    department = models.CharField(max_length=48)
    doctor = models.CharField(max_length=64)
    diagnosis_code = models.CharField(max_length=24)
    note = models.CharField(max_length=500, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "visits"
        indexes = [
            models.Index(fields=["patient_id", "-visit_date"], name="visits_patient_date_idx"),
            models.Index(fields=["visit_year", "-visit_date"], name="visits_year_date_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(visit_year__gte=2021) & models.Q(visit_year__lte=2026),
                name="visits_visit_year_check",
            ),
        ]


class LabResult(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, db_column="visit_id", related_name="labs")
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, db_column="patient_id", related_name="labs")
    result_year = models.IntegerField()
    test_code = models.CharField(max_length=24)
    value_num = models.DecimalField(max_digits=10, decimal_places=2)
    unit = models.CharField(max_length=16, default="")
    flag = models.CharField(max_length=2, default="N")  # N normal | H high | L low
    result_at = models.DateTimeField()

    class Meta:
        db_table = "lab_results"
        indexes = [
            models.Index(fields=["visit_id", "-result_at"], name="labs_visit_result_idx"),
            models.Index(fields=["result_year", "test_code", "-result_at"], name="labs_year_test_idx"),
            models.Index(fields=["result_year", "-result_at"], name="labs_abnormal_year_idx", condition=models.Q(flag__in=["H", "L"])),
            models.Index(fields=["-result_at"], name="labs_abnormal_any_idx", condition=models.Q(flag__in=["H", "L"])),
        ]


class AuditLog(models.Model):
    """写前审计日志：chain_hash 将每条记录链接成哈希链（防篡改）。故障 F5 篡改内容并破坏链；
    健康副本保存在 audit_log_archive。"""
    actor = models.CharField(max_length=64, default="system")
    action = models.CharField(max_length=64)
    object_type = models.CharField(max_length=48, default="")
    object_id = models.CharField(max_length=64, default="")
    detail = models.CharField(max_length=500, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    chain_hash = models.CharField(max_length=64, default="")

    class Meta:
        db_table = "audit_logs"


class AuditLogArchive(models.Model):
    """audit_logs 的逐夜完整副本（故障发生时由 scripts/inject_faults.py 保留的干净快照）。"""
    actor = models.CharField(max_length=64, default="system")
    action = models.CharField(max_length=64)
    object_type = models.CharField(max_length=48, default="")
    object_id = models.CharField(max_length=64, default="")
    detail = models.CharField(max_length=500, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    chain_hash = models.CharField(max_length=64, default="")

    class Meta:
        db_table = "audit_log_archive"


class VisitBackup(models.Model):
    """visits 的逐夜快照（真实的备份策略之一）：故障 F2 孤儿就诊的原始 patient_id 可从此恢复。"""
    id = models.BigIntegerField(primary_key=True)
    patient_id = models.IntegerField()
    visit_year = models.IntegerField()
    visit_date = models.DateField()
    department = models.CharField(max_length=48)
    doctor = models.CharField(max_length=64)
    diagnosis_code = models.CharField(max_length=24)
    note = models.CharField(max_length=500, default="")
    created_at = models.DateTimeField()

    class Meta:
        db_table = "visit_backup"
