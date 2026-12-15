"""数据清洗管道模块.

严格执行三阶段清洗并输出结构化清洗审计日志：
1. 缺失值处理：核心主键/时间/用户/事件类型缺失行直接剔除；渠道、商品分类等维度缺失自动填充默认值。
2. 重复值处理：按 event_id 精确去重（保留最后一条最新状态）。
3. 异常值处理：剔除未知事件类型、负金额、超过业务合理上限(>100,000元)的极端脏单、支付事件缺失订单号或金额<=0的异常记录、以及晚于当前时间+1天的未来脏时间戳。
"""
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
import uuid
import pandas as pd

REQUIRED_COLUMNS = {
    "event_id",
    "event_time",
    "user_id",
    "channel",
    "event_type",
    "product_id",
    "product_name",
    "category",
    "order_id",
    "quantity",
    "order_amount",
}

VALID_EVENT_TYPES = {"visit", "view", "cart", "order", "pay"}
MAX_VALID_ORDER_AMOUNT = 100_000.0


@dataclass
class CleaningAuditReport:
    """单批次数据清洗审计报告."""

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

    def to_dict(self) -> dict:
        return asdict(self)


class DataCleaningError(ValueError):
    """输入数据格式或列结构不合法异常."""


def clean_operations_dataframe(
    raw_df: pd.DataFrame,
    source_filename: str = "uploaded.csv",
    is_synthetic: bool = False,
    reference_now: datetime | None = None,
) -> tuple[pd.DataFrame, CleaningAuditReport]:
    """对原始运营行为与订单 DataFrame 执行标准化清洗并返回审计报告."""
    if raw_df is None or raw_df.empty:
        raise DataCleaningError("上传的数据集为空，无法执行清洗")

    missing_cols = REQUIRED_COLUMNS - set(raw_df.columns)
    if missing_cols:
        raise DataCleaningError(f"CSV 缺少必需字段: {', '.join(sorted(missing_cols))}")

    df = raw_df.copy()
    raw_rows = len(df)
    batch_id = f"BATCH-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
    now_cutoff = (reference_now or datetime.now()) + timedelta(days=1)

    # 统一清理字符串首尾空白，空字符串视同 NaN
    str_cols = ["event_id", "user_id", "channel", "event_type", "product_id", "product_name", "category", "order_id"]
    for col in str_cols:
        df[col] = df[col].astype("string").str.strip()
        df[col] = df[col].replace({"": pd.NA, "nan": pd.NA, "None": pd.NA, "NULL": pd.NA})

    # ================= 1. 缺失值处理 =================
    # 1.1 关键字段缺失剔除：event_id, event_time, user_id, event_type
    df["parsed_time"] = pd.to_datetime(df["event_time"], errors="coerce")
    critical_missing_mask = (
        df["event_id"].isna()
        | df["parsed_time"].isna()
        | df["user_id"].isna()
        | df["event_type"].isna()
    )
    missing_dropped = int(critical_missing_mask.sum())
    df = df.loc[~critical_missing_mask].copy()

    # 1.2 非关键字段缺失填充：channel -> '未归因渠道', category -> '未分类', quantity/order_amount -> 0
    channel_na = int(df["channel"].isna().sum())
    category_na = int(df["category"].isna().sum())
    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce")
    df["order_amount"] = pd.to_numeric(df["order_amount"], errors="coerce")
    qty_na = int(df["quantity"].isna().sum())
    amt_na = int(df["order_amount"].isna().sum())

    missing_filled = channel_na + category_na + qty_na + amt_na

    df["channel"] = df["channel"].fillna("未归因渠道")
    df["category"] = df["category"].fillna("未分类")
    df["quantity"] = df["quantity"].fillna(0).astype(int)
    df["order_amount"] = df["order_amount"].fillna(0.0).astype(float).round(2)

    # ================= 2. 重复值处理 =================
    before_dedup = len(df)
    df = df.sort_values("parsed_time").drop_duplicates(subset=["event_id"], keep="last")
    duplicates_removed = int(before_dedup - len(df))

    # ================= 3. 异常值处理 =================
    df["event_type"] = df["event_type"].str.lower()

    invalid_event_mask = ~df["event_type"].isin(VALID_EVENT_TYPES)
    negative_value_mask = (df["order_amount"] < 0) | (df["quantity"] < 0)
    extreme_amount_mask = df["order_amount"] > MAX_VALID_ORDER_AMOUNT
    future_time_mask = df["parsed_time"] > now_cutoff
    # 支付事件必须具备有效订单号且实付金额 > 0
    invalid_pay_mask = (df["event_type"] == "pay") & (
        df["order_id"].isna() | (df["order_amount"] <= 0) | (df["quantity"] <= 0)
    )

    outlier_mask = (
        invalid_event_mask
        | negative_value_mask
        | extreme_amount_mask
        | future_time_mask
        | invalid_pay_mask
    )
    outliers_breakdown = {
        "invalid_event_type": int(invalid_event_mask.sum()),
        "negative_amount_or_qty": int(negative_value_mask.sum()),
        "extreme_amount_gt_100k": int(extreme_amount_mask.sum()),
        "future_timestamp": int(future_time_mask.sum()),
        "invalid_pay_without_order_or_zero_amount": int(invalid_pay_mask.sum()),
    }
    outliers_removed = int(outlier_mask.sum())
    df = df.loc[~outlier_mask].copy()

    # 标准化输出字段
    df["event_time"] = df["parsed_time"].dt.tz_localize(None)
    df["event_date"] = df["event_time"].dt.date
    df["is_synthetic"] = bool(is_synthetic)
    df["batch_id"] = batch_id
    df = df.drop(columns=["parsed_time"]).reset_index(drop=True)

    report = CleaningAuditReport(
        batch_id=batch_id,
        source_filename=source_filename,
        is_synthetic=bool(is_synthetic),
        raw_rows=raw_rows,
        valid_rows=len(df),
        missing_dropped=missing_dropped,
        missing_filled=missing_filled,
        duplicates_removed=duplicates_removed,
        outliers_removed=outliers_removed,
        rules_detail={
            "missing_filled_breakdown": {
                "channel_filled": channel_na,
                "category_filled": category_na,
                "quantity_filled_zero": qty_na,
                "amount_filled_zero": amt_na,
            },
            "outliers_breakdown": outliers_breakdown,
            "max_valid_order_amount": MAX_VALID_ORDER_AMOUNT,
        },
    )
    return df, report
