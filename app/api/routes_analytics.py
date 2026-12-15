"""指标口径查询、核心看板指标与异常检测告警路由."""
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.entities import AnomalyRecord, UserAccount
from app.schemas.dto import AnomalyOut, KPISummaryOut
from app.services.metrics import (
    calculate_daily_trends,
    calculate_funnel,
    calculate_kpi_summary,
    calculate_retention_matrix,
    calculate_top_products,
)
from app.services.metrics_definitions import METRIC_DEFINITIONS, METRIC_VERSION
from app.services.repository import load_events_dataframe

router = APIRouter(prefix="/api/v1/analytics", tags=["3. 指标口径、看板与异常检测 (Analytics & Anomaly)"])


def _parse_channels(channel_csv: str | None) -> list[str] | None:
    if not channel_csv:
        return None
    items = [c.strip() for c in channel_csv.split(",") if c.strip()]
    return items or None


@router.get("/definitions", summary="查询统一指标口径字典")
def get_metric_definitions(_: Annotated[UserAccount, Depends(get_current_user)]):
    """返回当前生效的指标口径版本号及五大核心指标公式定义."""
    return {
        "metric_version": METRIC_VERSION,
        "metrics": METRIC_DEFINITIONS,
    }


@router.get("/kpi", response_model=KPISummaryOut, summary="获取核心 KPI 卡片汇总与环比")
def get_kpi_summary(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    start_date: date | None = Query(default=None, description="起始日期 YYYY-MM-DD"),
    end_date: date | None = Query(default=None, description="结束日期 YYYY-MM-DD"),
    channels: str | None = Query(default=None, description="逗号分隔的渠道名称"),
):
    df = load_events_dataframe(db)
    summary = calculate_kpi_summary(df, start_date, end_date, _parse_channels(channels))
    return KPISummaryOut(**summary)


@router.get("/trends", summary="获取按日/按渠道趋势序列")
def get_trends(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    channels: str | None = Query(default=None),
    by_channel: bool = Query(default=False, description="是否按渠道拆分时间序列"),
):
    df = load_events_dataframe(db)
    return calculate_daily_trends(df, start_date, end_date, _parse_channels(channels), by_channel=by_channel)


@router.get("/funnel", summary="获取五级转化漏斗数据")
def get_conversion_funnel(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    channels: str | None = Query(default=None),
):
    df = load_events_dataframe(db)
    return calculate_funnel(df, start_date, end_date, _parse_channels(channels))


@router.get("/retention", summary="获取新增用户队列留存矩阵 (D1/D3/D7)")
def get_retention_cohort(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    channels: str | None = Query(default=None),
):
    df = load_events_dataframe(db)
    return calculate_retention_matrix(df, start_date, end_date, _parse_channels(channels))


@router.get("/top-products", summary="获取 Top 热销商品排行")
def get_top_products(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    channels: str | None = Query(default=None),
    top_n: int = Query(default=10, ge=1, le=50),
):
    df = load_events_dataframe(db)
    return calculate_top_products(df, start_date, end_date, _parse_channels(channels), top_n=top_n)


@router.get("/anomalies", response_model=list[AnomalyOut], summary="查询异常检测告警列表")
def list_anomalies(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    channel: str | None = Query(default=None, description="如 ALL 或具体渠道名"),
    severity: str | None = Query(default=None, description="HIGH 或 MEDIUM"),
):
    q = db.query(AnomalyRecord)
    if start_date:
        q = q.filter(AnomalyRecord.metric_date >= start_date)
    if end_date:
        q = q.filter(AnomalyRecord.metric_date <= end_date)
    if channel:
        q = q.filter(AnomalyRecord.channel == channel)
    if severity:
        q = q.filter(AnomalyRecord.severity == severity.upper())

    rows = q.order_by(AnomalyRecord.metric_date.desc(), AnomalyRecord.id.asc()).all()
    return [
        AnomalyOut(
            metric_date=r.metric_date,
            channel=r.channel,
            metric_name=r.metric_name,
            current_value=r.current_value,
            baseline_value=r.baseline_value,
            change_pct=r.change_pct,
            rule_triggered=r.rule_triggered,
            severity=r.severity,
            description=r.description,
        )
        for r in rows
    ]
