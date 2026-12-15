"""Streamlit 运营数据分析与自动周报可视化看板.

支持双模式无缝运行：
1. 前后端分离模式（默认）：连接 FastAPI (`API_BASE_URL`)，完整走 OAuth2 JWT 鉴权与 RESTful 接口。
2. 云端单容器直连模式（当 `STANDALONE_MODE=true` 或未启动外部 FastAPI 时自动启用）：直接调用 `app.services` 与数据库，支持一键零成本部署到 Streamlit Community Cloud 进行简历在线演示。
"""
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import sys

import httpx
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# 确保项目根目录在模块搜索路径中
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.database import Base, SessionLocal, engine
from app.core.security import verify_password
from app.models.entities import AnomalyRecord, CleaningLog, OperationEvent, UserAccount, WeeklyReport
from app.services.metrics import (
    calculate_daily_trends,
    calculate_funnel,
    calculate_kpi_summary,
    calculate_retention_matrix,
    calculate_top_products,
)
from app.services.metrics_definitions import METRIC_DEFINITIONS, METRIC_VERSION
from app.services.repository import (
    bootstrap_sample_data_if_empty,
    ensure_default_users,
    generate_and_persist_weekly_report,
    ingest_dataframe,
    load_events_dataframe,
)

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
FORCE_STANDALONE = os.getenv("STANDALONE_MODE", "false").lower() == "true"

st.set_page_config(
    page_title="运营数据分析与自动周报平台",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _check_backend_alive() -> bool:
    """探测 FastAPI 后端是否在线."""
    if FORCE_STANDALONE:
        return False
    try:
        resp = httpx.get(f"{API_BASE_URL}/health", timeout=1.5)
        return resp.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def _ensure_local_db_ready() -> None:
    """单容器直连模式下确保本地表结构、账号与内置模拟数据已初始化."""
    Base.metadata.create_all(bind=engine)
    sample_csv = ROOT_DIR / "data" / "sample_operations_data.csv"
    if not sample_csv.exists():
        from scripts.generate_sample_data import generate_synthetic_csv

        generate_synthetic_csv(sample_csv)
    db = SessionLocal()
    try:
        ensure_default_users(db)
        bootstrap_sample_data_if_empty(db)
    finally:
        db.close()


class PlatformClient:
    """统一封装 API 模式与单容器直连模式的数据访问客户端."""

    def __init__(self, use_api: bool, token: str | None = None, username: str = "", role: str = "analyst"):
        self.use_api = use_api
        self.token = token
        self.username = username
        self.role = role

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    @classmethod
    def login(cls, username: str, password: str) -> "PlatformClient":
        api_online = _check_backend_alive()
        if api_online:
            resp = httpx.post(
                f"{API_BASE_URL}/api/v1/auth/login",
                data={"username": username, "password": password},
                timeout=8.0,
            )
            if resp.status_code != 200:
                detail = resp.json().get("detail", "登录失败")
                raise ValueError(detail)
            body = resp.json()
            return cls(
                use_api=True,
                token=body["access_token"],
                username=body["username"],
                role=body["role"],
            )

        # 单容器直连鉴权
        _ensure_local_db_ready()
        db = SessionLocal()
        try:
            user = (
                db.query(UserAccount)
                .filter(UserAccount.username == username, UserAccount.is_active.is_(True))
                .first()
            )
            if not user or not verify_password(password, user.password_hash):
                raise ValueError("用户名或密码错误")
            return cls(use_api=False, token="standalone-session", username=user.username, role=user.role)
        finally:
            db.close()

    def get_metadata(self) -> dict:
        if self.use_api:
            r = httpx.get(f"{API_BASE_URL}/api/v1/data/metadata", headers=self._headers(), timeout=10.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            df = load_events_dataframe(db)
            if df.empty:
                return {"total_valid_events": 0, "min_date": None, "max_date": None, "channels": [], "has_synthetic_data": False}
            dates = pd.to_datetime(df["event_date"]).dt.date
            return {
                "total_valid_events": len(df),
                "min_date": dates.min().isoformat(),
                "max_date": dates.max().isoformat(),
                "channels": sorted(df["channel"].dropna().unique().tolist()),
                "has_synthetic_data": bool(df["is_synthetic"].any()),
            }
        finally:
            db.close()

    def get_kpi(self, start_d: date, end_d: date, channels: list[str]) -> dict:
        if self.use_api:
            params = {"start_date": start_d.isoformat(), "end_date": end_d.isoformat()}
            if channels:
                params["channels"] = ",".join(channels)
            r = httpx.get(f"{API_BASE_URL}/api/v1/analytics/kpi", params=params, headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            return calculate_kpi_summary(load_events_dataframe(db), start_d, end_d, channels or None)
        finally:
            db.close()

    def get_trends(self, start_d: date, end_d: date, channels: list[str], by_channel: bool = False) -> list[dict]:
        if self.use_api:
            params = {"start_date": start_d.isoformat(), "end_date": end_d.isoformat(), "by_channel": by_channel}
            if channels:
                params["channels"] = ",".join(channels)
            r = httpx.get(f"{API_BASE_URL}/api/v1/analytics/trends", params=params, headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            return calculate_daily_trends(load_events_dataframe(db), start_d, end_d, channels or None, by_channel=by_channel)
        finally:
            db.close()

    def get_funnel(self, start_d: date, end_d: date, channels: list[str]) -> list[dict]:
        if self.use_api:
            params = {"start_date": start_d.isoformat(), "end_date": end_d.isoformat()}
            if channels:
                params["channels"] = ",".join(channels)
            r = httpx.get(f"{API_BASE_URL}/api/v1/analytics/funnel", params=params, headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            return calculate_funnel(load_events_dataframe(db), start_d, end_d, channels or None)
        finally:
            db.close()

    def get_retention(self, start_d: date, end_d: date, channels: list[str]) -> list[dict]:
        if self.use_api:
            params = {"start_date": start_d.isoformat(), "end_date": end_d.isoformat()}
            if channels:
                params["channels"] = ",".join(channels)
            r = httpx.get(f"{API_BASE_URL}/api/v1/analytics/retention", params=params, headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            return calculate_retention_matrix(load_events_dataframe(db), start_d, end_d, channels or None)
        finally:
            db.close()

    def get_top_products(self, start_d: date, end_d: date, channels: list[str], top_n: int = 10) -> list[dict]:
        if self.use_api:
            params = {"start_date": start_d.isoformat(), "end_date": end_d.isoformat(), "top_n": top_n}
            if channels:
                params["channels"] = ",".join(channels)
            r = httpx.get(f"{API_BASE_URL}/api/v1/analytics/top-products", params=params, headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            return calculate_top_products(load_events_dataframe(db), start_d, end_d, channels or None, top_n=top_n)
        finally:
            db.close()

    def get_anomalies(self, start_d: date, end_d: date) -> list[dict]:
        if self.use_api:
            params = {"start_date": start_d.isoformat(), "end_date": end_d.isoformat()}
            r = httpx.get(f"{API_BASE_URL}/api/v1/analytics/anomalies", params=params, headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            rows = (
                db.query(AnomalyRecord)
                .filter(AnomalyRecord.metric_date >= start_d, AnomalyRecord.metric_date <= end_d)
                .order_by(AnomalyRecord.metric_date.desc())
                .all()
            )
            return [
                {
                    "metric_date": r.metric_date.isoformat(),
                    "channel": r.channel,
                    "metric_name": r.metric_name,
                    "current_value": r.current_value,
                    "baseline_value": r.baseline_value,
                    "change_pct": r.change_pct,
                    "rule_triggered": r.rule_triggered,
                    "severity": r.severity,
                    "description": r.description,
                }
                for r in rows
            ]
        finally:
            db.close()

    def get_cleaning_logs(self) -> list[dict]:
        if self.use_api:
            r = httpx.get(f"{API_BASE_URL}/api/v1/data/cleaning-logs", headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            logs = db.query(CleaningLog).order_by(CleaningLog.id.desc()).limit(30).all()
            return [
                {
                    "batch_id": l.batch_id,
                    "source_filename": l.source_filename,
                    "is_synthetic": l.is_synthetic,
                    "raw_rows": l.raw_rows,
                    "valid_rows": l.valid_rows,
                    "missing_dropped": l.missing_dropped,
                    "missing_filled": l.missing_filled,
                    "duplicates_removed": l.duplicates_removed,
                    "outliers_removed": l.outliers_removed,
                    "rules_detail": json.loads(l.rules_detail_json),
                    "operator": l.operator,
                    "created_at": l.created_at.isoformat(),
                }
                for l in logs
            ]
        finally:
            db.close()

    def upload_csv(self, filename: str, file_bytes: bytes, replace_existing: bool, is_synthetic: bool) -> dict:
        if self.role != "admin":
            raise PermissionError("当前账号为只读分析师 (analyst)，无权上传或覆盖数据")
        if self.use_api:
            r = httpx.post(
                f"{API_BASE_URL}/api/v1/data/upload-csv",
                files={"file": (filename, file_bytes, "text/csv")},
                data={"replace_existing": str(replace_existing).lower(), "is_synthetic": str(is_synthetic).lower()},
                headers=self._headers(),
                timeout=30.0,
            )
            if r.status_code >= 400:
                raise ValueError(r.json().get("detail", "上传失败"))
            return r.json()
        db = SessionLocal()
        try:
            raw_df = pd.read_csv(io.BytesIO(file_bytes))
            audit = ingest_dataframe(db, raw_df, filename, operator=self.username, is_synthetic=is_synthetic, replace_existing=replace_existing)
            return {"message": "数据接入与清洗完成", "audit": audit.to_dict()}
        finally:
            db.close()

    def generate_report(self, period_end: date, push_webhook: bool, push_email: bool, webhook_url: str | None) -> dict:
        if self.role != "admin":
            raise PermissionError("当前账号为只读分析师 (analyst)，仅管理员可触发生成与外部推送")
        if self.use_api:
            payload = {
                "period_end": period_end.isoformat(),
                "push_webhook": push_webhook,
                "push_email": push_email,
                "webhook_url_override": webhook_url or None,
            }
            r = httpx.post(f"{API_BASE_URL}/api/v1/reports/generate", json=payload, headers=self._headers(), timeout=30.0)
            if r.status_code >= 400:
                raise ValueError(r.json().get("detail", "生成周报失败"))
            return r.json()
        db = SessionLocal()
        try:
            rep = generate_and_persist_weekly_report(
                db=db,
                period_end=period_end,
                generated_by=self.username,
                push_webhook=push_webhook,
                push_email=push_email,
                webhook_url_override=webhook_url or None,
            )
            return {"report_code": rep.report_code, "notify_status": rep.notify_status}
        finally:
            db.close()

    def list_reports(self) -> list[dict]:
        if self.use_api:
            r = httpx.get(f"{API_BASE_URL}/api/v1/reports", headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            rows = db.query(WeeklyReport).order_by(WeeklyReport.id.desc()).limit(20).all()
            return [
                {
                    "report_code": r.report_code,
                    "period_start": r.period_start.isoformat(),
                    "period_end": r.period_end.isoformat(),
                    "metric_version": r.metric_version,
                    "data_snapshot_hash": r.data_snapshot_hash,
                    "summary": json.loads(r.summary_json),
                    "markdown_path": r.markdown_path,
                    "pdf_path": r.pdf_path,
                    "notify_status": r.notify_status,
                    "generated_by": r.generated_by,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]
        finally:
            db.close()

    def get_report_detail(self, report_code: str) -> dict:
        if self.use_api:
            r = httpx.get(f"{API_BASE_URL}/api/v1/reports/{report_code}", headers=self._headers(), timeout=15.0)
            r.raise_for_status()
            return r.json()
        db = SessionLocal()
        try:
            row = db.query(WeeklyReport).filter(WeeklyReport.report_code == report_code).first()
            return {
                "report_code": row.report_code,
                "markdown_content": row.markdown_content,
                "markdown_path": row.markdown_path,
                "pdf_path": row.pdf_path,
            }
        finally:
            db.close()

    def download_report_bytes(self, report_code: str, fmt: str, fallback_path: str) -> bytes:
        if self.use_api:
            r = httpx.get(
                f"{API_BASE_URL}/api/v1/reports/{report_code}/download/{fmt}",
                headers=self._headers(),
                timeout=15.0,
            )
            r.raise_for_status()
            return r.content
        return Path(fallback_path).read_bytes()


# ==================== 登录鉴权视图 ====================
if "client" not in st.session_state:
    st.session_state.client = None

if st.session_state.client is None:
    st.title("📊 运营数据分析与自动周报平台")
    st.caption("数据接入清洗 · 统一指标口径管理 · 趋势/漏斗/留存/Top商品看板 · 智能异常检测 · 定时可追溯周报")

    col_left, col_mid, col_right = st.columns([1, 1.2, 1])
    with col_mid:
        st.subheader("🔐 身份认证登录 (JWT RBAC)")
        quick_role = st.radio(
            "快捷填入演示账号：",
            options=["管理员 (admin / 全部读写权限)", "分析师 (analyst / 只读看板权限)"],
            horizontal=True,
        )
        default_user = "admin" if "admin" in quick_role else "analyst"
        default_pwd = "admin123" if default_user == "admin" else "analyst123"

        with st.form("login_form"):
            username_in = st.text_input("用户名", value=default_user)
            password_in = st.text_input("密码", value=default_pwd, type="password")
            submitted = st.form_submit_button("登录进入平台", use_container_width=True, type="primary")
            if submitted:
                try:
                    st.session_state.client = PlatformClient.login(username_in.strip(), password_in)
                    st.rerun()
                except Exception as exc:  # noqa: BLE001
                    st.error(f"登录失败：{exc}")

        st.info(
            "**权限说明**：\n"
            "- **管理员 (`admin` / `admin123`)**：可上传 CSV、触发数据清洗、生成并推送周报。\n"
            "- **分析师 (`analyst` / `analyst123`)**：只读访问所有看板、漏斗、留存矩阵、异常列表与下载历史周报。"
        )
    st.stop()


# ==================== 主看板视图 ====================
client: PlatformClient = st.session_state.client
meta = client.get_metadata()

with st.sidebar:
    st.markdown("### 👤 当前会话")
    role_badge = "🟢 管理员 (读写)" if client.role == "admin" else "🔵 分析师 (只读)"
    mode_badge = "FastAPI 后端鉴权" if client.use_api else "云端直连引擎"
    st.write(f"**账号**：`{client.username}`  \n**角色**：{role_badge}  \n**运行架构**：`{mode_badge}`")
    if st.button("退出登录", use_container_width=True):
        st.session_state.client = None
        st.rerun()

    st.divider()
    st.markdown("### 🎛️ 全局分析筛选器")
    if meta["min_date"] and meta["max_date"]:
        min_d = date.fromisoformat(meta["min_date"])
        max_d = date.fromisoformat(meta["max_date"])
        default_start = max(min_d, max_d - timedelta(days=13))
        date_range = st.date_input(
            "统计日期区间",
            value=(default_start, max_d),
            min_value=min_d,
            max_value=max_d,
        )
        if isinstance(date_range, tuple) and len(date_range) == 2:
            sel_start, sel_end = date_range
        else:
            sel_start = sel_end = date_range[0] if isinstance(date_range, tuple) else date_range
    else:
        sel_start = sel_end = date.today()

    all_channels = meta.get("channels", [])
    sel_channels = st.multiselect("获客渠道筛选（留空代表全渠道）", options=all_channels, default=all_channels)
    st.caption(f"当前库内有效事件数：**{meta['total_valid_events']:,}** 条  \n指标口径版本：`{METRIC_VERSION}`")

st.title("📊 运营数据分析与自动周报平台")
if meta.get("has_synthetic_data"):
    st.warning(
        "**【数据标注声明】** 当前数据集包含系统内置的 **`[模拟业务数据 / Synthetic Data]`**（固定种子可复现，已注入真实脏数据样本与异常波动场景），仅作平台功能演示与测试验证，非编造真实企业经营结果。",
        icon="🧪",
    )

tab_overview, tab_anomaly, tab_report, tab_ingest, tab_dict = st.tabs(
    [
        "📈 核心经营看板 (趋势/漏斗/留存/商品)",
        "🚨 智能异常检测告警",
        "📑 自动周报生成与推送",
        "🧹 数据接入与清洗日志",
        "📘 指标口径治理文档",
    ]
)

# ==================== Tab 1: 核心经营看板 ====================
with tab_overview:
    kpi = client.get_kpi(sel_start, sel_end, sel_channels)

    def _fmt_delta(v: float | None) -> str | None:
        if v is None:
            return None
        return f"{v * 100:+.2f}% 环比"

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("成交总额 (GMV)", f"¥{kpi['gmv']:,.2f}", _fmt_delta(kpi.get("gmv_wow_pct")))
    c2.metric("已支付订单数", f"{kpi['paid_orders']:,} 单", _fmt_delta(kpi.get("orders_wow_pct")))
    c3.metric("笔单价 (AOV)", f"¥{kpi['aov']:,.2f}", f"ARPPU ¥{kpi['arppu']:,.2f}", delta_color="off")
    c4.metric("整体支付转化率", f"{kpi['conversion_rate']*100:.2f}%", f"访问 {kpi['visit_uv']:,} UV", delta_color="off")
    c5.metric(
        "新增次日留存均值",
        f"{kpi['day1_retention_avg']*100:.2f}%",
        f"7日留存 {kpi['day7_retention_avg']*100:.2f}%",
        delta_color="off",
    )

    st.divider()

    # 1. 按日期与按渠道趋势
    col_t1, col_t2 = st.columns([1.35, 1])
    daily_trends = client.get_trends(sel_start, sel_end, sel_channels, by_channel=False)
    channel_trends = client.get_trends(sel_start, sel_end, sel_channels, by_channel=True)

    with col_t1:
        st.subheader("📅 按日 GMV 与支付订单趋势")
        if daily_trends:
            t_df = pd.DataFrame(daily_trends)
            fig_trend = go.Figure()
            fig_trend.add_trace(
                go.Bar(name="已支付订单数", x=t_df["date"], y=t_df["paid_orders"], yaxis="y2", opacity=0.35)
            )
            fig_trend.add_trace(
                go.Scatter(name="GMV (元)", x=t_df["date"], y=t_df["gmv"], mode="lines+markers", line=dict(width=3))
            )
            fig_trend.update_layout(
                height=360,
                margin=dict(l=10, r=10, t=20, b=10),
                yaxis=dict(title="GMV (元)"),
                yaxis2=dict(title="订单数", overlaying="y", side="right", showgrid=False),
                legend=dict(orientation="h", y=1.12),
            )
            st.plotly_chart(fig_trend, use_container_width=True)
        else:
            st.info("所选区间暂无趋势数据")

    with col_t2:
        st.subheader("📡 分渠道 GMV 趋势对比")
        if channel_trends:
            ch_df = pd.DataFrame(channel_trends)
            fig_ch = px.area(
                ch_df,
                x="date",
                y="gmv",
                color="channel",
                labels={"date": "日期", "gmv": "GMV (元)", "channel": "渠道"},
            )
            fig_ch.update_layout(height=360, margin=dict(l=10, r=10, t=20, b=10), legend=dict(orientation="h", y=1.12))
            st.plotly_chart(fig_ch, use_container_width=True)
        else:
            st.info("所选区间暂无分渠道数据")

    # 2. 转化漏斗与队列留存热力矩阵
    col_f, col_r = st.columns([1, 1.35])
    with col_f:
        st.subheader("🔻 五级用户转化漏斗")
        funnel_data = client.get_funnel(sel_start, sel_end, sel_channels)
        if funnel_data:
            f_df = pd.DataFrame(funnel_data)
            fig_funnel = go.Figure(
                go.Funnel(
                    y=f_df["step_label"],
                    x=f_df["uv"],
                    textinfo="value+percent initial+percent previous",
                )
            )
            fig_funnel.update_layout(height=360, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_funnel, use_container_width=True)

    with col_r:
        st.subheader("🧲 新增用户队列留存矩阵 (Cohort Retention)")
        ret_data = client.get_retention(sel_start, sel_end, sel_channels)
        if ret_data:
            ret_df = pd.DataFrame(ret_data)
            disp_df = pd.DataFrame(
                {
                    "新增队列日期": ret_df["cohort_date"],
                    "新增用户数": ret_df["cohort_size"],
                    "次日留存 (+1d)": ret_df["day1_rate"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "未到期"),
                    "3日留存 (+3d)": ret_df["day3_rate"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "未到期"),
                    "7日留存 (+7d)": ret_df["day7_rate"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "未到期"),
                }
            )
            st.dataframe(disp_df, use_container_width=True, height=340, hide_index=True)
        else:
            st.info("暂无留存队列数据")

    # 3. Top 商品排行
    st.subheader("🏆 Top 10 热销商品榜单（按已支付 GMV）")
    top_prods = client.get_top_products(sel_start, sel_end, sel_channels, top_n=10)
    if top_prods:
        p_df = pd.DataFrame(top_prods)
        col_p1, col_p2 = st.columns([1.1, 1.2])
        with col_p1:
            fig_prod = px.bar(
                p_df.sort_values("gmv", ascending=True),
                x="gmv",
                y="product_name",
                color="category",
                orientation="h",
                labels={"gmv": "GMV (元)", "product_name": "商品名称", "category": "品类"},
            )
            fig_prod.update_layout(height=340, margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig_prod, use_container_width=True)
        with col_p2:
            show_p = p_df.copy()
            show_p["gmv"] = show_p["gmv"].map(lambda v: f"¥{v:,.2f}")
            show_p["gmv_share"] = show_p["gmv_share"].map(lambda v: f"{v*100:.1f}%")
            show_p.columns = ["排名", "SKU编号", "商品名称", "品类", "成交额(GMV)", "GMV占比", "支付订单数", "销售件数", "购买人数"]
            st.dataframe(show_p, use_container_width=True, height=340, hide_index=True)

# ==================== Tab 2: 异常检测告警 ====================
with tab_anomaly:
    st.subheader("🚨 同比环比、固定阈值与 Z-Score 异常检测列表")
    st.caption("内置规则：周同比下跌 ≥20% (`WoW_DROP_ALERT`)、日环比非季节性下跌 ≥25% (`DoD_DROP_ALERT`)、支付转化率 <3.0% (`THRESHOLD_MIN_CONVERSION`)、7日滑动窗口暴涨 (`ZSCORE_SPIKE_ALERT`)。")
    anomalies = client.get_anomalies(sel_start, sel_end)
    if not anomalies:
        st.success("当前筛选日期范围内未检测到指标异常！")
    else:
        high_cnt = sum(1 for a in anomalies if a["severity"] == "HIGH")
        med_cnt = len(anomalies) - high_cnt
        a_c1, a_c2, a_c3 = st.columns(3)
        a_c1.metric("区间异常总数", f"{len(anomalies)} 条")
        a_c2.metric("🔴 高危告警 (HIGH)", f"{high_cnt} 条")
        a_c3.metric("🟠 关注告警 (MEDIUM)", f"{med_cnt} 条")

        anom_df = pd.DataFrame(anomalies)
        anom_df["change_pct"] = anom_df["change_pct"].map(lambda x: f"{x*100:+.1f}%")
        anom_df.columns = ["异常日期", "渠道维度", "指标名称", "当前值", "对比基线", "偏离幅度", "触发规则", "严重等级", "诊断说明"]
        st.dataframe(anom_df, use_container_width=True, hide_index=True)

# ==================== Tab 3: 自动周报生成与推送 ====================
with tab_report:
    st.subheader("📑 可追溯自动周报中心 (Markdown & PDF 双格式 + Webhook/邮件推送)")
    st.caption("定时调度器默认每周一 08:30 自动生成并归档；每份周报均绑定指标口径版本与 SHA-256 数据快照指纹。")

    if client.role == "admin":
        with st.expander("⚡ 手动触发周报生成与即时推送（管理员专属）", expanded=True):
            rc1, rc2, rc3 = st.columns([1, 1, 1.5])
            report_end_d = rc1.date_input("周报统计截止日（自动往前推7天）", value=sel_end)
            push_wh = rc2.checkbox("同步推送企业微信/飞书 Webhook", value=True)
            push_em = rc2.checkbox("同步发送 SMTP 邮件 (含PDF附件)", value=False)
            wh_override = rc3.text_input("可选 Webhook URL（留空则走环境变量或本地演练模式）", placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...")

            if st.button("立即生成可追溯周报", type="primary"):
                try:
                    res = client.generate_report(report_end_d, push_wh, push_em, wh_override.strip() or None)
                    st.success(f"周报生成成功！编号：`{res['report_code']}` | 推送状态：`{res['notify_status']}`")
                except Exception as exc:  # noqa: BLE001
                    st.error(f"生成失败：{exc}")
    else:
        st.info("🔒 当前账号为 **分析师 (`analyst` 只读权限)**，可查阅与下载全部历史周报；手动生成与外部推送功能仅对管理员开放。")

    reports = client.list_reports()
    if not reports:
        st.warning("暂无已归档周报，请使用管理员账号点击上方按钮一键生成。")
    else:
        selected_code = st.selectbox(
            "选择历史归档周报预览与下载：",
            options=[r["report_code"] for r in reports],
            format_func=lambda code: next(
                f"{r['report_code']} | 周期 {r['period_start']} ~ {r['period_end']} | 指纹 {r['data_snapshot_hash']} | 状态 {r['notify_status']}"
                for r in reports
                if r["report_code"] == code
            ),
        )
        cur_meta = next(r for r in reports if r["report_code"] == selected_code)
        detail = client.get_report_detail(selected_code)

        dl_c1, dl_c2, _ = st.columns([1, 1, 3])
        md_bytes = detail["markdown_content"].encode("utf-8")
        dl_c1.download_button(
            "⬇️ 下载 Markdown 周报 (.md)",
            data=md_bytes,
            file_name=f"{selected_code}.md",
            mime="text/markdown",
            use_container_width=True,
        )
        try:
            pdf_bytes = client.download_report_bytes(selected_code, "pdf", cur_meta["pdf_path"])
            dl_c2.download_button(
                "⬇️ 下载排版 PDF 周报 (.pdf)",
                data=pdf_bytes,
                file_name=f"{selected_code}.pdf",
                mime="application/pdf",
                use_container_width=True,
            )
        except Exception:  # noqa: BLE001
            dl_c2.warning("PDF 文件未在本地磁盘找到")

        with st.container(border=True):
            st.markdown(detail["markdown_content"])

# ==================== Tab 4: 数据接入与清洗日志 ====================
with tab_ingest:
    st.subheader("🧹 业务 CSV 上传与自动化数据清洗审计")
    if client.role == "admin":
        with st.form("csv_upload_form"):
            up_file = st.file_uploader("选择业务行为与订单 CSV 文件（支持 UTF-8 / GBK）", type=["csv"])
            uc1, uc2 = st.columns(2)
            replace_flag = uc1.checkbox("全量替换现有数据（不勾选则按 event_id 增量幂等合并）", value=False)
            synth_flag = uc2.checkbox("标记该批次为模拟/测试数据", value=False)
            up_submit = st.form_submit_button("上传并执行三阶段清洗管道", type="primary")
            if up_submit:
                if not up_file:
                    st.warning("请先选择需要上传的 CSV 文件")
                else:
                    try:
                        res = client.upload_csv(up_file.name, up_file.getvalue(), replace_flag, synth_flag)
                        st.success(f"清洗入库完成！批次号 `{res['audit']['batch_id']}`，有效入库 {res['audit']['valid_rows']} 行。")
                        st.json(res["audit"])
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"清洗或入库失败：{exc}")
    else:
        st.info("🔒 当前账号为 **分析师 (`analyst` 只读权限)**，仅可审计下方清洗日志；上传 CSV 需切换管理员账号。")

    st.markdown("#### 📜 历史清洗审计日志 (`cleaning_logs`)")
    logs = client.get_cleaning_logs()
    if logs:
        log_df = pd.DataFrame(
            [
                {
                    "批次号 (batch_id)": l["batch_id"],
                    "数据文件": l["source_filename"],
                    "模拟数据": "是" if l["is_synthetic"] else "否",
                    "原始行数": l["raw_rows"],
                    "有效入库行数": l["valid_rows"],
                    "关键缺失剔除": l["missing_dropped"],
                    "非关键缺失填充": l["missing_filled"],
                    "重复剔除": l["duplicates_removed"],
                    "异常值拦截": l["outliers_removed"],
                    "操作人": l["operator"],
                    "清洗时间": l["created_at"][:19],
                }
                for l in logs
            ]
        )
        st.dataframe(log_df, use_container_width=True, hide_index=True)
        with st.expander("查看最近一次清洗的异常与填充规则明细 JSON"):
            st.json(logs[0]["rules_detail"])

# ==================== Tab 5: 指标口径治理文档 ====================
with tab_dict:
    st.subheader(f"📘 统一指标口径字典 (版本 `{METRIC_VERSION}`)")
    st.markdown("所有看板卡片、API 接口与自动周报均严格共享以下唯一口径注册表定义，确保跨部门数据对齐可验证：")
    dict_df = pd.DataFrame(METRIC_DEFINITIONS)
    dict_df.columns = ["指标编码", "指标名称", "单位", "标准计算公式", "统计范围与过滤规则", "边界与除零处理", "口径版本"]
    st.table(dict_df)
