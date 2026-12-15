"""核心业务指标计算引擎 (纯函数实现，解耦存储层，便于高覆盖率单元测试).

覆盖指标：
- GMV、已支付订单数、笔单价 (AOV)、付费客单价 (ARPPU)
- 五级漏斗与整体支付转化率 (visit -> view -> cart -> order -> pay)
- 新增用户次日/3日/7日队列留存率 (Cohort Retention)
- 按日/按渠道趋势序列
- Top 商品销售排行
"""
from datetime import date, timedelta
import pandas as pd


FUNNEL_STEPS = [
    ("visit", "1. 访问首页 (Visit)"),
    ("view", "2. 浏览商品 (View)"),
    ("cart", "3. 加入购物车 (Cart)"),
    ("order", "4. 提交订单 (Order)"),
    ("pay", "5. 完成支付 (Pay)"),
]


def _filter_df(
    df: pd.DataFrame,
    start_date: date | None = None,
    end_date: date | None = None,
    channels: list[str] | None = None,
) -> pd.DataFrame:
    """按日期区间与渠道过滤标准化事件表."""
    if df.empty:
        return df.copy()
    out = df.copy()
    out["event_date"] = pd.to_datetime(out["event_date"]).dt.date
    if start_date is not None:
        out = out[out["event_date"] >= start_date]
    if end_date is not None:
        out = out[out["event_date"] <= end_date]
    if channels:
        out = out[out["channel"].isin(channels)]
    return out


def calculate_retention_matrix(
    full_df: pd.DataFrame,
    start_date: date | None = None,
    end_date: date | None = None,
    channels: list[str] | None = None,
) -> list[dict]:
    """计算新增用户队列留存矩阵 (Day1 / Day3 / Day7).

    注意：用户在所选渠道集内的首次活跃日期定义为该用户的 Cohort 日期。
    若距离数据集最大观测日期不足 N 天，对应留存率返回 None（避免未成熟窗口失真）。
    """
    if full_df.empty:
        return []

    scoped = full_df.copy()
    scoped["event_date"] = pd.to_datetime(scoped["event_date"]).dt.date
    if channels:
        scoped = scoped[scoped["channel"].isin(channels)]
    if scoped.empty:
        return []

    max_observed_date: date = scoped["event_date"].max()

    # 每个用户的首次活跃日
    user_first = (
        scoped.groupby("user_id", as_index=False)["event_date"]
        .min()
        .rename(columns={"event_date": "cohort_date"})
    )
    user_active_days = scoped[["user_id", "event_date"]].drop_duplicates()
    merged = user_active_days.merge(user_first, on="user_id", how="inner")
    merged["day_offset"] = (
        pd.to_datetime(merged["event_date"]) - pd.to_datetime(merged["cohort_date"])
    ).dt.days

    cohort_sizes = user_first.groupby("cohort_date")["user_id"].nunique()
    cohort_dates = sorted(cohort_sizes.index)
    if start_date is not None:
        cohort_dates = [d for d in cohort_dates if d >= start_date]
    if end_date is not None:
        cohort_dates = [d for d in cohort_dates if d <= end_date]

    results: list[dict] = []
    for c_date in cohort_dates:
        c_size = int(cohort_sizes.loc[c_date])
        sub = merged[merged["cohort_date"] == c_date]
        row = {
            "cohort_date": c_date.isoformat(),
            "cohort_size": c_size,
            "day1_rate": None,
            "day3_rate": None,
            "day7_rate": None,
        }
        for offset, key in [(1, "day1_rate"), (3, "day3_rate"), (7, "day7_rate")]:
            if c_date + timedelta(days=offset) <= max_observed_date and c_size > 0:
                retained = int(sub[sub["day_offset"] == offset]["user_id"].nunique())
                row[key] = round(retained / c_size, 4)
        results.append(row)
    return results


def calculate_kpi_summary(
    full_df: pd.DataFrame,
    start_date: date | None = None,
    end_date: date | None = None,
    channels: list[str] | None = None,
) -> dict:
    """计算指定周期的核心 KPI 汇总及上一等长周期环比 (WoW)."""
    if full_df.empty:
        today = date.today()
        return {
            "period_start": start_date or today,
            "period_end": end_date or today,
            "gmv": 0.0,
            "paid_orders": 0,
            "paid_users": 0,
            "visit_uv": 0,
            "aov": 0.0,
            "arppu": 0.0,
            "conversion_rate": 0.0,
            "day1_retention_avg": 0.0,
            "day7_retention_avg": 0.0,
            "gmv_wow_pct": None,
            "orders_wow_pct": None,
            "has_synthetic_data": False,
        }

    dates_series = pd.to_datetime(full_df["event_date"]).dt.date
    actual_start = start_date or dates_series.min()
    actual_end = end_date or dates_series.max()

    cur = _filter_df(full_df, actual_start, actual_end, channels)
    pay_df = cur[cur["event_type"] == "pay"]
    visit_df = cur[cur["event_type"] == "visit"]

    gmv = round(float(pay_df["order_amount"].sum()), 2) if not pay_df.empty else 0.0
    paid_orders = int(pay_df["order_id"].dropna().nunique()) if not pay_df.empty else 0
    paid_users = int(pay_df["user_id"].nunique()) if not pay_df.empty else 0
    visit_uv = int(visit_df["user_id"].nunique()) if not visit_df.empty else 0

    aov = round(gmv / paid_orders, 2) if paid_orders > 0 else 0.0
    arppu = round(gmv / paid_users, 2) if paid_users > 0 else 0.0
    conversion_rate = round(paid_users / visit_uv, 4) if visit_uv > 0 else 0.0

    # 留存均值（仅针对已成熟的 Cohort 取平均；若当前最近7天队列尚未满7天，自动取恰在本周期内满7天的上一周新增队列）
    retention_rows = calculate_retention_matrix(full_df, actual_start, actual_end, channels)
    d1_vals = [r["day1_rate"] for r in retention_rows if r["day1_rate"] is not None]
    d7_vals = [r["day7_rate"] for r in retention_rows if r["day7_rate"] is not None]
    if not d7_vals:
        matured_d7_rows = calculate_retention_matrix(
            full_df,
            actual_start - timedelta(days=7),
            actual_end - timedelta(days=7),
            channels,
        )
        d7_vals = [r["day7_rate"] for r in matured_d7_rows if r["day7_rate"] is not None]
    day1_avg = round(sum(d1_vals) / len(d1_vals), 4) if d1_vals else 0.0
    day7_avg = round(sum(d7_vals) / len(d7_vals), 4) if d7_vals else 0.0

    # 计算上一等长周期对比
    span_days = (actual_end - actual_start).days + 1
    prev_end = actual_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span_days - 1)
    prev_df = _filter_df(full_df, prev_start, prev_end, channels)
    prev_pay = prev_df[prev_df["event_type"] == "pay"]

    prev_gmv = float(prev_pay["order_amount"].sum()) if not prev_pay.empty else 0.0
    prev_orders = int(prev_pay["order_id"].dropna().nunique()) if not prev_pay.empty else 0

    gmv_wow = round((gmv - prev_gmv) / prev_gmv, 4) if prev_gmv > 0 else None
    orders_wow = round((paid_orders - prev_orders) / prev_orders, 4) if prev_orders > 0 else None

    has_synthetic = bool(cur["is_synthetic"].any()) if "is_synthetic" in cur.columns and not cur.empty else False

    return {
        "period_start": actual_start,
        "period_end": actual_end,
        "gmv": gmv,
        "paid_orders": paid_orders,
        "paid_users": paid_users,
        "visit_uv": visit_uv,
        "aov": aov,
        "arppu": arppu,
        "conversion_rate": conversion_rate,
        "day1_retention_avg": day1_avg,
        "day7_retention_avg": day7_avg,
        "gmv_wow_pct": gmv_wow,
        "orders_wow_pct": orders_wow,
        "has_synthetic_data": has_synthetic,
    }


def calculate_daily_trends(
    full_df: pd.DataFrame,
    start_date: date | None = None,
    end_date: date | None = None,
    channels: list[str] | None = None,
    by_channel: bool = False,
) -> list[dict]:
    """按日（或按日+渠道）聚合趋势指标序列：GMV、订单数、访问UV、支付UV、客单价、转化率."""
    cur = _filter_df(full_df, start_date, end_date, channels)
    if cur.empty:
        return []

    group_cols = ["event_date", "channel"] if by_channel else ["event_date"]

    visits = (
        cur[cur["event_type"] == "visit"]
        .groupby(group_cols)["user_id"]
        .nunique()
        .rename("visit_uv")
    )
    pays_df = cur[cur["event_type"] == "pay"]
    pay_agg = pays_df.groupby(group_cols).agg(
        gmv=("order_amount", "sum"),
        paid_orders=("order_id", "nunique"),
        paid_users=("user_id", "nunique"),
    )

    combined = pd.concat([visits, pay_agg], axis=1).fillna(0).reset_index()
    combined = combined.sort_values(group_cols)

    records: list[dict] = []
    for _, r in combined.iterrows():
        gmv = round(float(r["gmv"]), 2)
        orders = int(r["paid_orders"])
        v_uv = int(r["visit_uv"])
        p_uv = int(r["paid_users"])
        item = {
            "date": r["event_date"].isoformat(),
            "gmv": gmv,
            "paid_orders": orders,
            "visit_uv": v_uv,
            "paid_users": p_uv,
            "aov": round(gmv / orders, 2) if orders > 0 else 0.0,
            "conversion_rate": round(p_uv / v_uv, 4) if v_uv > 0 else 0.0,
        }
        if by_channel:
            item["channel"] = str(r["channel"])
        records.append(item)
    return records


def calculate_funnel(
    full_df: pd.DataFrame,
    start_date: date | None = None,
    end_date: date | None = None,
    channels: list[str] | None = None,
) -> list[dict]:
    """计算五级用户转化漏斗（包含整体转化率与相邻环节转化率）."""
    cur = _filter_df(full_df, start_date, end_date, channels)
    results: list[dict] = []
    top_uv = 0
    prev_uv = 0

    for idx, (step_code, step_label) in enumerate(FUNNEL_STEPS):
        uv = int(cur[cur["event_type"] == step_code]["user_id"].nunique()) if not cur.empty else 0
        if idx == 0:
            top_uv = uv
            step_rate = 1.0 if uv > 0 else 0.0
        else:
            step_rate = round(uv / prev_uv, 4) if prev_uv > 0 else 0.0

        overall_rate = round(uv / top_uv, 4) if top_uv > 0 else 0.0
        results.append(
            {
                "step_code": step_code,
                "step_label": step_label,
                "uv": uv,
                "step_conversion_rate": step_rate,
                "overall_conversion_rate": overall_rate,
            }
        )
        prev_uv = uv
    return results


def calculate_top_products(
    full_df: pd.DataFrame,
    start_date: date | None = None,
    end_date: date | None = None,
    channels: list[str] | None = None,
    top_n: int = 10,
) -> list[dict]:
    """按已支付 GMV 降序计算 Top 商品榜单."""
    cur = _filter_df(full_df, start_date, end_date, channels)
    pay_df = cur[cur["event_type"] == "pay"]
    if pay_df.empty:
        return []

    total_gmv = float(pay_df["order_amount"].sum())
    grouped = (
        pay_df.groupby(["product_id", "product_name", "category"], dropna=False)
        .agg(
            gmv=("order_amount", "sum"),
            paid_orders=("order_id", "nunique"),
            units_sold=("quantity", "sum"),
            buyers=("user_id", "nunique"),
        )
        .reset_index()
        .sort_values("gmv", ascending=False)
        .head(top_n)
    )

    items: list[dict] = []
    for rank, (_, r) in enumerate(grouped.iterrows(), start=1):
        gmv = round(float(r["gmv"]), 2)
        items.append(
            {
                "rank": rank,
                "product_id": str(r["product_id"] or "UNKNOWN"),
                "product_name": str(r["product_name"] or "未知商品"),
                "category": str(r["category"] or "未分类"),
                "gmv": gmv,
                "gmv_share": round(gmv / total_gmv, 4) if total_gmv > 0 else 0.0,
                "paid_orders": int(r["paid_orders"]),
                "units_sold": int(r["units_sold"]),
                "buyers": int(r["buyers"]),
            }
        )
    return items
