"""数据持久化与业务编排仓储层 (Repository & Application Service)."""
import json
from pathlib import Path
import pandas as pd
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.models.entities import (
    AnomalyRecord,
    CleaningLog,
    OperationEvent,
    UserAccount,
    WeeklyReport,
)
from app.services.anomaly import AnomalyConfig, detect_anomalies
from app.services.cleaning import CleaningAuditReport, clean_operations_dataframe
from app.services.notifier import send_email_notification, send_webhook_notification
from app.services.report_generator import build_weekly_report


def ensure_default_users(db: Session) -> None:
    """幂等初始化管理员 (admin) 与只读分析师 (analyst) 默认账号."""
    settings = get_settings()
    defaults = [
        (settings.ADMIN_USERNAME, settings.ADMIN_PASSWORD, "admin"),
        (settings.ANALYST_USERNAME, settings.ANALYST_PASSWORD, "analyst"),
    ]
    changed = False
    for username, raw_pwd, role in defaults:
        exists = db.query(UserAccount).filter(UserAccount.username == username).first()
        if not exists:
            db.add(
                UserAccount(
                    username=username,
                    password_hash=hash_password(raw_pwd),
                    role=role,
                    is_active=True,
                )
            )
            changed = True
    if changed:
        db.commit()


def ingest_dataframe(
    db: Session,
    raw_df: pd.DataFrame,
    source_filename: str,
    operator: str = "admin",
    is_synthetic: bool = False,
    replace_existing: bool = False,
) -> CleaningAuditReport:
    """执行数据清洗、持久化有效事件、记录清洗审计日志并刷新异常告警表."""
    cleaned_df, audit = clean_operations_dataframe(
        raw_df=raw_df,
        source_filename=source_filename,
        is_synthetic=is_synthetic,
    )

    if replace_existing:
        db.query(OperationEvent).delete()
    else:
        # 幂等保护：若包含已存在的 event_id，先剔除旧记录后覆盖写入最新状态
        incoming_ids = cleaned_df["event_id"].tolist()
        chunk_size = 800
        for i in range(0, len(incoming_ids), chunk_size):
            batch_ids = incoming_ids[i : i + chunk_size]
            db.query(OperationEvent).filter(OperationEvent.event_id.in_(batch_ids)).delete(
                synchronize_session=False
            )

    records = cleaned_df.to_dict(orient="records")
    for rec in records:
        # 将 pandas <NA> / NaN 转为 Python None 以兼容 SQLAlchemy
        for nullable_col in ("product_id", "product_name", "category", "order_id"):
            if pd.isna(rec.get(nullable_col)):
                rec[nullable_col] = None

    db.bulk_insert_mappings(OperationEvent, records)

    log_entry = CleaningLog(
        batch_id=audit.batch_id,
        source_filename=audit.source_filename,
        is_synthetic=audit.is_synthetic,
        raw_rows=audit.raw_rows,
        valid_rows=audit.valid_rows,
        missing_dropped=audit.missing_dropped,
        missing_filled=audit.missing_filled,
        duplicates_removed=audit.duplicates_removed,
        outliers_removed=audit.outliers_removed,
        rules_detail_json=json.dumps(audit.rules_detail, ensure_ascii=False),
        operator=operator,
    )
    db.add(log_entry)
    db.commit()

    refresh_anomalies_in_db(db)
    return audit


def load_events_dataframe(db: Session) -> pd.DataFrame:
    """从数据库加载全部清洗后的有效事件为标准化 DataFrame."""
    rows = db.query(OperationEvent).all()
    if not rows:
        return pd.DataFrame()

    data = [
        {
            "batch_id": r.batch_id,
            "event_id": r.event_id,
            "event_time": r.event_time,
            "event_date": r.event_date,
            "user_id": r.user_id,
            "channel": r.channel,
            "event_type": r.event_type,
            "product_id": r.product_id,
            "product_name": r.product_name,
            "category": r.category,
            "order_id": r.order_id,
            "quantity": r.quantity,
            "order_amount": r.order_amount,
            "is_synthetic": r.is_synthetic,
        }
        for r in rows
    ]
    return pd.DataFrame(data)


def get_anomaly_config_from_settings() -> AnomalyConfig:
    """读取环境变量配置的异常检测阈值."""
    s = get_settings()
    return AnomalyConfig(
        dod_drop_threshold=s.ANOMALY_DOD_DROP_THRESHOLD,
        wow_drop_threshold=s.ANOMALY_WOW_DROP_THRESHOLD,
        min_conversion_rate=s.ANOMALY_MIN_CONVERSION_RATE,
        zscore_threshold=s.ANOMALY_ZSCORE_THRESHOLD,
    )


def refresh_anomalies_in_db(db: Session) -> int:
    """基于当前全量有效数据重算异常记录并落库."""
    df = load_events_dataframe(db)
    db.query(AnomalyRecord).delete()
    if df.empty:
        db.commit()
        return 0

    detected = detect_anomalies(
        df,
        include_channels=True,
        config=get_anomaly_config_from_settings(),
    )
    for item in detected:
        db.add(
            AnomalyRecord(
                metric_date=item.metric_date,
                channel=item.channel,
                metric_name=item.metric_name,
                current_value=item.current_value,
                baseline_value=item.baseline_value,
                change_pct=item.change_pct,
                rule_triggered=item.rule_triggered,
                severity=item.severity,
                description=item.description,
            )
        )
    db.commit()
    return len(detected)


def generate_and_persist_weekly_report(
    db: Session,
    period_end=None,
    generated_by: str = "scheduler",
    push_webhook: bool = False,
    push_email: bool = False,
    webhook_url_override: str | None = None,
) -> WeeklyReport:
    """生成周报、写入归档表，并按需执行邮件或 Webhook 推送."""
    settings = get_settings()
    df = load_events_dataframe(db)
    built = build_weekly_report(
        full_df=df,
        reports_dir=settings.REPORTS_DIR,
        period_end=period_end,
        anomaly_config=get_anomaly_config_from_settings(),
    )

    notify_statuses: list[str] = []
    if push_webhook:
        wh_res = send_webhook_notification(
            report_code=built["report_code"],
            markdown_text=built["markdown_content"],
            webhook_url=webhook_url_override,
        )
        notify_statuses.append(f"webhook:{wh_res['status']}")
    if push_email:
        em_res = send_email_notification(
            subject=f"【自动运营周报】{built['report_code']}",
            markdown_text=built["markdown_content"],
            pdf_path=built["pdf_path"],
        )
        notify_statuses.append(f"email:{em_res['status']}")

    status_str = ",".join(notify_statuses) if notify_statuses else "generated_only"

    entity = WeeklyReport(
        report_code=built["report_code"],
        period_start=built["period_start"],
        period_end=built["period_end"],
        metric_version=built["metric_version"],
        data_snapshot_hash=built["data_snapshot_hash"],
        summary_json=built["summary_json"],
        markdown_content=built["markdown_content"],
        markdown_path=built["markdown_path"],
        pdf_path=built["pdf_path"],
        notify_status=status_str,
        generated_by=generated_by,
    )
    db.add(entity)
    db.commit()
    db.refresh(entity)
    return entity


def bootstrap_sample_data_if_empty(db: Session) -> bool:
    """若数据库尚无业务数据且内置模拟 CSV 存在，自动完成首次导入，保证开箱即用."""
    has_events = db.query(OperationEvent.id).first() is not None
    if has_events:
        return False

    sample_path = Path(get_settings().SAMPLE_DATA_PATH)
    if not sample_path.exists():
        return False

    raw_df = pd.read_csv(sample_path)
    ingest_dataframe(
        db=db,
        raw_df=raw_df,
        source_filename=f"[内置模拟数据] {sample_path.name}",
        operator="system_bootstrap",
        is_synthetic=True,
        replace_existing=True,
    )
    return True
