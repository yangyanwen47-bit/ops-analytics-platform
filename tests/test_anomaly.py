"""异常检测引擎单元测试 (周同比下跌、日环比下跌、转化率阈值红线、Z-Score 突增)."""
from datetime import date, timedelta
import pandas as pd

from app.services.anomaly import AnomalyConfig, detect_anomalies


def _build_10_days_events() -> pd.DataFrame:
    """构造 10 天平稳基线 + 第 9 天暴涨 + 第 10 天转化率与 GMV 暴跌的数据集."""
    start = date(2026, 12, 1)
    rows = []
    eid = 0

    for offset in range(10):
        cur = start + timedelta(days=offset)
        # 每天固定 100 个访问 UV
        for u in range(100):
            eid += 1
            rows.append(
                {
                    "event_id": f"V-{eid}",
                    "event_date": cur,
                    "user_id": f"U-{offset}-{u}",
                    "channel": "抖音直播",
                    "event_type": "visit",
                    "product_id": None,
                    "product_name": None,
                    "category": None,
                    "order_id": None,
                    "quantity": 0,
                    "order_amount": 0.0,
                }
            )

        # 前 8 天平稳：每天 8 人支付，每人 100 元 => GMV ~800，转化率 8%
        if offset < 8:
            pay_cnt = 8
            unit_amt = 100.0 + (offset % 2) * 5.0  # 轻微方差使 rolling std > 0
        elif offset == 8:
            # 第 9 天 (2026-12-09)：大促暴涨 => 20 人支付，GMV = 2400
            pay_cnt = 20
            unit_amt = 120.0
        else:
            # 第 10 天 (2026-12-10)：故障暴跌 => 仅 1 人支付 100 元 => GMV = 100，转化率 1.0% (< 3.0%)
            pay_cnt = 1
            unit_amt = 100.0

        for p in range(pay_cnt):
            eid += 1
            rows.append(
                {
                    "event_id": f"P-{eid}",
                    "event_date": cur,
                    "user_id": f"U-{offset}-{p}",
                    "channel": "抖音直播",
                    "event_type": "pay",
                    "product_id": "SKU-1",
                    "product_name": "测试商品",
                    "category": "数码",
                    "order_id": f"ORD-{offset}-{p}",
                    "quantity": 1,
                    "order_amount": unit_amt,
                }
            )

    return pd.DataFrame(rows)


def test_detect_anomalies_wow_conversion_and_zscore():
    df = _build_10_days_events()
    cfg = AnomalyConfig(
        dod_drop_threshold=-0.25,
        wow_drop_threshold=-0.20,
        min_conversion_rate=0.03,
        zscore_threshold=2.2,
    )
    anomalies = detect_anomalies(df, include_channels=False, config=cfg)
    rules_by_date = {(a.metric_date.isoformat(), a.rule_triggered) for a in anomalies}

    # 第 9 天应触发 Z-Score 暴涨告警
    assert ("2026-12-09", "ZSCORE_SPIKE_ALERT") in rules_by_date
    # 第 10 天应同时触发 GMV 周同比下跌告警 与 支付转化率低于 3% 阈值红线告警
    assert ("2026-12-10", "WoW_DROP_ALERT") in rules_by_date
    assert ("2026-12-10", "THRESHOLD_MIN_CONVERSION") in rules_by_date
