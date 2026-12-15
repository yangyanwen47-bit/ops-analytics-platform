"""核心指标口径计算单元测试 (GMV、订单数、客单价、漏斗转化率、队列留存率、Top商品)."""
from datetime import date
import pandas as pd
import pytest

from app.services.metrics import (
    calculate_funnel,
    calculate_kpi_summary,
    calculate_retention_matrix,
    calculate_top_products,
)


def _build_fixture_df() -> pd.DataFrame:
    """构造可精确手算校验的测试数据集.

    2026-12-01:
      - U1: visit -> view -> cart -> order -> pay (ORD-1, 200元, SKU-A)
      - U2: visit -> view -> cart -> order -> pay (ORD-2, 100元, SKU-B) & 第二笔 pay (ORD-3, 300元, SKU-A)
      - U3: visit -> view (未加购未支付)
      - U4: visit (仅访问)
      => 当日: Visit UV = 4, Pay UV = 2, Paid Orders = 3, GMV = 600.0
      => AOV = 600 / 3 = 200.0, ARPPU = 600 / 2 = 300.0, Conversion Rate = 2 / 4 = 0.50

    2026-12-02 (用于校验次日留存):
      - U1 再次访问 (留存)
      - U3 再次访问 (留存)
      => 2026-12-01 新增队列 4 人中，次日留存 2 人 (U1, U3) => D1 留存率 = 2 / 4 = 0.50
    """
    records = [
        # 2026-12-01
        ("E1", date(2026, 12, 1), "U1", "抖音直播", "visit", None, None, None, None, 0, 0.0),
        ("E2", date(2026, 12, 1), "U1", "抖音直播", "view", "SKU-A", "耳机", "影音", None, 0, 0.0),
        ("E3", date(2026, 12, 1), "U1", "抖音直播", "cart", "SKU-A", "耳机", "影音", None, 1, 0.0),
        ("E4", date(2026, 12, 1), "U1", "抖音直播", "order", "SKU-A", "耳机", "影音", "ORD-1", 1, 200.0),
        ("E5", date(2026, 12, 1), "U1", "抖音直播", "pay", "SKU-A", "耳机", "影音", "ORD-1", 1, 200.0),
        ("E6", date(2026, 12, 1), "U2", "微信私域", "visit", None, None, None, None, 0, 0.0),
        ("E7", date(2026, 12, 1), "U2", "微信私域", "view", "SKU-B", "充电器", "配件", None, 0, 0.0),
        ("E8", date(2026, 12, 1), "U2", "微信私域", "cart", "SKU-B", "充电器", "配件", None, 1, 0.0),
        ("E9", date(2026, 12, 1), "U2", "微信私域", "order", "SKU-B", "充电器", "配件", "ORD-2", 1, 100.0),
        ("E10", date(2026, 12, 1), "U2", "微信私域", "pay", "SKU-B", "充电器", "配件", "ORD-2", 1, 100.0),
        ("E11", date(2026, 12, 1), "U2", "微信私域", "pay", "SKU-A", "耳机", "影音", "ORD-3", 1, 300.0),
        ("E12", date(2026, 12, 1), "U3", "抖音直播", "visit", None, None, None, None, 0, 0.0),
        ("E13", date(2026, 12, 1), "U3", "抖音直播", "view", "SKU-A", "耳机", "影音", None, 0, 0.0),
        ("E14", date(2026, 12, 1), "U4", "自然搜索", "visit", None, None, None, None, 0, 0.0),
        # 2026-12-02 (老客复访)
        ("E15", date(2026, 12, 2), "U1", "抖音直播", "visit", None, None, None, None, 0, 0.0),
        ("E16", date(2026, 12, 2), "U3", "抖音直播", "visit", None, None, None, None, 0, 0.0),
    ]
    cols = [
        "event_id",
        "event_date",
        "user_id",
        "channel",
        "event_type",
        "product_id",
        "product_name",
        "category",
        "order_id",
        "quantity",
        "order_amount",
    ]
    df = pd.DataFrame(records, columns=cols)
    df["is_synthetic"] = True
    return df


def test_kpi_summary_exact_values():
    df = _build_fixture_df()
    kpi = calculate_kpi_summary(df, start_date=date(2026, 12, 1), end_date=date(2026, 12, 1))

    assert kpi["gmv"] == pytest.approx(600.0)
    assert kpi["paid_orders"] == 3
    assert kpi["paid_users"] == 2
    assert kpi["visit_uv"] == 4
    assert kpi["aov"] == pytest.approx(200.0)
    assert kpi["arppu"] == pytest.approx(300.0)
    assert kpi["conversion_rate"] == pytest.approx(0.50)
    assert kpi["day1_retention_avg"] == pytest.approx(0.50)


def test_kpi_empty_dataframe_zero_division_safety():
    kpi = calculate_kpi_summary(pd.DataFrame())
    assert kpi["gmv"] == 0.0
    assert kpi["paid_orders"] == 0
    assert kpi["aov"] == 0.0
    assert kpi["conversion_rate"] == 0.0


def test_funnel_and_top_products():
    df = _build_fixture_df()
    funnel = calculate_funnel(df, start_date=date(2026, 12, 1), end_date=date(2026, 12, 1))
    uv_by_step = {f["step_code"]: f["uv"] for f in funnel}
    assert uv_by_step == {"visit": 4, "view": 3, "cart": 2, "order": 2, "pay": 2}

    top = calculate_top_products(df, start_date=date(2026, 12, 1), end_date=date(2026, 12, 1))
    assert len(top) == 2
    assert top[0]["product_id"] == "SKU-A"
    assert top[0]["gmv"] == pytest.approx(500.0)
    assert top[0]["gmv_share"] == pytest.approx(500.0 / 600.0, rel=1e-3)


def test_cohort_retention_maturity_window():
    df = _build_fixture_df()
    matrix = calculate_retention_matrix(df)
    c_day1 = next(r for r in matrix if r["cohort_date"] == "2026-12-01")
    assert c_day1["cohort_size"] == 4
    assert c_day1["day1_rate"] == pytest.approx(0.50)
    # 数据最新日期为 12-02，因此 12-01 队列尚未满 3 天和 7 天，应安全返回 None
    assert c_day1["day3_rate"] is None
    assert c_day1["day7_rate"] is None
