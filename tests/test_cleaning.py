"""数据清洗管道单元测试."""
from datetime import datetime
import pandas as pd
import pytest

from app.services.cleaning import DataCleaningError, clean_operations_dataframe


def _make_base_rows() -> list[dict]:
    return [
        {
            "event_id": "E1",
            "event_time": "2026-12-01 10:00:00",
            "user_id": "U1",
            "channel": "抖音直播",
            "event_type": "visit",
            "product_id": "",
            "product_name": "",
            "category": "",
            "order_id": "",
            "quantity": 0,
            "order_amount": 0.0,
        },
        {
            "event_id": "E2",
            "event_time": "2026-12-01 10:05:00",
            "user_id": "U1",
            "channel": "",  # 非关键字段缺失 -> 自动填充为 '未归因渠道'
            "event_type": "pay",
            "product_id": "SKU-1",
            "product_name": "耳机",
            "category": "",  # 填充 '未分类'
            "order_id": "ORD-1",
            "quantity": 1,
            "order_amount": 299.0,
        },
    ]


def test_cleaning_handles_missing_duplicates_and_outliers():
    rows = _make_base_rows()
    # 1. 注入重复 event_id (更新后的金额为 319.0)
    dup = dict(rows[1])
    dup["event_time"] = "2026-12-01 10:06:00"
    dup["order_amount"] = 319.0
    rows.append(dup)

    # 2. 注入关键字段缺失 (缺失 user_id)
    miss_user = dict(rows[0])
    miss_user["event_id"] = "E_MISS_USER"
    miss_user["user_id"] = ""
    rows.append(miss_user)

    # 3. 注入异常值：负金额、超上限、未来时间、无订单号的无效 pay
    neg = dict(rows[1], event_id="E_NEG", order_amount=-50.0)
    extreme = dict(rows[1], event_id="E_EXT", order_amount=250000.0)
    future = dict(rows[0], event_id="E_FUT", event_time="2099-05-01 00:00:00")
    bad_pay = dict(rows[1], event_id="E_BADPAY", order_id="", order_amount=0.0)
    rows.extend([neg, extreme, future, bad_pay])

    raw_df = pd.DataFrame(rows)
    cleaned_df, audit = clean_operations_dataframe(
        raw_df,
        source_filename="unit_test.csv",
        is_synthetic=True,
        reference_now=datetime(2026, 12, 15, 12, 0, 0),
    )

    assert audit.raw_rows == 8
    assert audit.missing_dropped == 1
    assert audit.duplicates_removed == 1
    assert audit.outliers_removed == 4
    assert audit.valid_rows == 2
    assert len(cleaned_df) == 2

    pay_row = cleaned_df[cleaned_df["event_id"] == "E2"].iloc[0]
    assert pay_row["order_amount"] == 319.0
    assert pay_row["channel"] == "未归因渠道"
    assert pay_row["category"] == "未分类"


def test_cleaning_rejects_missing_required_columns():
    bad_df = pd.DataFrame([{"event_id": "E1", "user_id": "U1"}])
    with pytest.raises(DataCleaningError, match="缺少必需字段"):
        clean_operations_dataframe(bad_df)
