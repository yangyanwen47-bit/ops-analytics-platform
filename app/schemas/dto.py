"""Pydantic 接口请求与响应数据结构 (DTO)."""
from datetime import date, datetime
from pydantic import BaseModel, Field


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str


class UserInfoResponse(BaseModel):
    username: str
    role: str
    is_active: bool


class CleaningLogOut(BaseModel):
    batch_id: str
    source_filename: str
    is_synthetic: bool
    raw_rows: int
    valid_rows: int
    missing_dropped: int
    missing_filled: int
    duplicates_removed: int
    outliers_removed: int
    rules_detail: dict
    operator: str
    created_at: datetime


class KPISummaryOut(BaseModel):
    period_start: date
    period_end: date
    gmv: float
    paid_orders: int
    paid_users: int
    visit_uv: int
    aov: float
    arppu: float
    conversion_rate: float
    day1_retention_avg: float
    day7_retention_avg: float
    gmv_wow_pct: float | None = None
    orders_wow_pct: float | None = None
    has_synthetic_data: bool = False


class AnomalyOut(BaseModel):
    metric_date: date
    channel: str
    metric_name: str
    current_value: float
    baseline_value: float
    change_pct: float
    rule_triggered: str
    severity: str
    description: str


class GenerateReportRequest(BaseModel):
    period_end: date | None = Field(default=None, description="周报截止日期（默认取数据最新日期，往前推7天）")
    push_webhook: bool = Field(default=False, description="是否同步触发 Webhook 推送")
    push_email: bool = Field(default=False, description="是否同步触发邮件推送")
    webhook_url_override: str | None = Field(default=None, description="可选临时覆盖的 Webhook URL")


class WeeklyReportOut(BaseModel):
    report_code: str
    period_start: date
    period_end: date
    metric_version: str
    data_snapshot_hash: str
    summary: dict
    markdown_path: str
    pdf_path: str
    notify_status: str
    generated_by: str
    created_at: datetime
