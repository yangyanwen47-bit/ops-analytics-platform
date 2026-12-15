"""内置模拟运营与订单数据集生成脚本.

【重要声明】本脚本生成的 data/sample_operations_data.csv 属于【模拟业务数据 / Synthetic Data】，
固定随机种子 (seed=2026) 以保证每次生成与测试结果 100% 可复现，包含：
1. 连续 35 天、4 大获客渠道、8 款核心商品的完整五级漏斗行为 (visit -> view -> cart -> order -> pay) 与跨日复访留存；
2. 刻意注入的典型脏数据（缺失主键、缺失渠道、重复 event_id、负金额退款错单、超 10 万极端脏单、2099 年未来时间戳），用于验证数据清洗日志；
3. 刻意注入的 2 处业务异常（倒数第 3 天抖音直播间支付接口抖动导致转化率跌破 2% 且 GMV 周同比大跌；倒数第 6 天大促爆量），用于验证异常检测与周报预警。
"""
from datetime import date, datetime, time, timedelta
from pathlib import Path
import random
import pandas as pd


CHANNELS = [
    ("抖音直播", 0.36, 0.085),
    ("小红书种草", 0.26, 0.075),
    ("微信私域", 0.22, 0.115),
    ("自然搜索", 0.16, 0.068),
]

PRODUCTS = [
    ("SKU-101", "智能降噪蓝牙耳机 Pro", "数码影音", 399.0),
    ("SKU-102", "便携氮化镓 65W 快充头", "数码配件", 129.0),
    ("SKU-103", "人体工学护腰办公坐垫", "家居健康", 189.0),
    ("SKU-104", "无线磁吸充电宝 10000mAh", "数码配件", 159.0),
    ("SKU-105", "极简铝合金笔记本支架", "办公外设", 119.0),
    ("SKU-106", "机械键盘无线三模 87键", "办公外设", 329.0),
    ("SKU-107", "高清护眼屏幕挂灯", "家居健康", 249.0),
    ("SKU-108", "运动骨传导防水耳机", "数码影音", 459.0),
]


def generate_synthetic_csv(
    output_path: Path,
    end_date: date = date(2026, 12, 14),
    num_days: int = 35,
    seed: int = 2026,
) -> dict:
    """生成带脏数据与可解释业务波动的模拟运营 CSV."""
    rng = random.Random(seed)
    start_date = end_date - timedelta(days=num_days - 1)

    anomaly_drop_day = end_date - timedelta(days=2)   # 模拟支付通道异常日
    anomaly_spike_day = end_date - timedelta(days=5)  # 模拟周年庆大促日

    rows: list[dict] = []
    historical_users_by_channel: dict[str, list[str]] = {c[0]: [] for c in CHANNELS}
    event_seq = 100000
    order_seq = 500000
    user_seq = 1000

    for day_idx in range(num_days):
        cur_day = start_date + timedelta(days=day_idx)
        is_weekend = cur_day.weekday() >= 5
        day_multiplier = 1.22 if is_weekend else 1.0
        if cur_day == anomaly_spike_day:
            day_multiplier *= 1.65

        for ch_name, traffic_share, base_pay_conv in CHANNELS:
            base_daily_uv = int(260 * traffic_share * day_multiplier + rng.randint(-6, 8))

            # 组合老客回访（构造真实的 D1/D3/D7 留存率）与新客获取
            pool = historical_users_by_channel[ch_name]
            returning_count = min(len(pool), int(base_daily_uv * 0.34))
            returning_users = rng.sample(pool, returning_count) if returning_count > 0 else []

            new_count = max(10, base_daily_uv - returning_count)
            new_users = []
            for _ in range(new_count):
                user_seq += 1
                uid = f"U{user_seq:05d}"
                new_users.append(uid)
                pool.append(uid)

            # 控制历史池大小使近期新客留存更显著
            if len(pool) > 360:
                historical_users_by_channel[ch_name] = pool[-360:]

            active_users = returning_users + new_users

            # 计算当日转化率参数
            pay_conv_target = base_pay_conv
            if cur_day == anomaly_drop_day and ch_name == "抖音直播":
                # 注入异常：抖音直播当日支付率骤降至 ~1.4%，导致 GMV 周同比与转化率双告警
                pay_conv_target = 0.014

            for uid in active_users:
                hr = rng.randint(8, 23)
                minute = rng.randint(0, 59)
                base_dt = datetime.combine(cur_day, time(hr, minute, rng.randint(0, 59)))

                # Step 1: visit
                event_seq += 1
                rows.append(
                    {
                        "event_id": f"EVT-{event_seq}",
                        "event_time": base_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "user_id": uid,
                        "channel": ch_name,
                        "event_type": "visit",
                        "product_id": "",
                        "product_name": "",
                        "category": "",
                        "order_id": "",
                        "quantity": 0,
                        "order_amount": 0.0,
                    }
                )

                # Step 2: view (~68% of visit)
                if rng.random() > 0.68:
                    continue
                sku_id, sku_name, sku_cat, sku_price = rng.choice(PRODUCTS)
                event_seq += 1
                rows.append(
                    {
                        "event_id": f"EVT-{event_seq}",
                        "event_time": (base_dt + timedelta(seconds=35)).strftime("%Y-%m-%d %H:%M:%S"),
                        "user_id": uid,
                        "channel": ch_name,
                        "event_type": "view",
                        "product_id": sku_id,
                        "product_name": sku_name,
                        "category": sku_cat,
                        "order_id": "",
                        "quantity": 0,
                        "order_amount": 0.0,
                    }
                )

                # Step 3: cart (~42% of view)
                if rng.random() > 0.42:
                    continue
                qty = 1 if rng.random() < 0.78 else 2
                event_seq += 1
                rows.append(
                    {
                        "event_id": f"EVT-{event_seq}",
                        "event_time": (base_dt + timedelta(seconds=95)).strftime("%Y-%m-%d %H:%M:%S"),
                        "user_id": uid,
                        "channel": ch_name,
                        "event_type": "cart",
                        "product_id": sku_id,
                        "product_name": sku_name,
                        "category": sku_cat,
                        "order_id": "",
                        "quantity": qty,
                        "order_amount": 0.0,
                    }
                )

                # Step 4: order (~52% of cart)
                if rng.random() > 0.52:
                    continue
                order_seq += 1
                oid = f"ORD-{order_seq}"
                amt = round(sku_price * qty * rng.uniform(0.92, 1.0), 2)
                event_seq += 1
                rows.append(
                    {
                        "event_id": f"EVT-{event_seq}",
                        "event_time": (base_dt + timedelta(seconds=160)).strftime("%Y-%m-%d %H:%M:%S"),
                        "user_id": uid,
                        "channel": ch_name,
                        "event_type": "order",
                        "product_id": sku_id,
                        "product_name": sku_name,
                        "category": sku_cat,
                        "order_id": oid,
                        "quantity": qty,
                        "order_amount": amt,
                    }
                )

                # Step 5: pay (校准使整体 pay/visit 逼近 pay_conv_target)
                cond_pay_prob = min(0.92, pay_conv_target / (0.68 * 0.42 * 0.52))
                if rng.random() <= cond_pay_prob:
                    event_seq += 1
                    rows.append(
                        {
                            "event_id": f"EVT-{event_seq}",
                            "event_time": (base_dt + timedelta(seconds=210)).strftime("%Y-%m-%d %H:%M:%S"),
                            "user_id": uid,
                            "channel": ch_name,
                            "event_type": "pay",
                            "product_id": sku_id,
                            "product_name": sku_name,
                            "category": sku_cat,
                            "order_id": oid,
                            "quantity": qty,
                            "order_amount": amt,
                        }
                    )

    # ================= 注入可验证的脏数据样本（测试清洗日志） =================
    # 1) 重复记录 (3条)
    for dup_row in rows[10:13]:
        rows.append(dict(dup_row))

    # 2) 关键字段缺失：缺失 user_id / event_time (3条 -> 应被剔除)
    rows.append(
        {
            "event_id": "EVT-DIRTY-MISS-1",
            "event_time": f"{end_date.isoformat()} 10:00:00",
            "user_id": "",
            "channel": "抖音直播",
            "event_type": "visit",
            "product_id": "",
            "product_name": "",
            "category": "",
            "order_id": "",
            "quantity": 0,
            "order_amount": 0.0,
        }
    )
    rows.append(
        {
            "event_id": "EVT-DIRTY-MISS-2",
            "event_time": "",
            "user_id": "U01005",
            "channel": "微信私域",
            "event_type": "visit",
            "product_id": "",
            "product_name": "",
            "category": "",
            "order_id": "",
            "quantity": 0,
            "order_amount": 0.0,
        }
    )

    # 3) 非关键字段缺失：缺失 channel (2条 -> 应自动填充为 '未归因渠道')
    for idx in range(2):
        rows.append(
            {
                "event_id": f"EVT-DIRTY-FILL-{idx+1}",
                "event_time": f"{end_date.isoformat()} 11:1{idx}:00",
                "user_id": f"U0101{idx}",
                "channel": "",
                "event_type": "visit",
                "product_id": "",
                "product_name": "",
                "category": "",
                "order_id": "",
                "quantity": 0,
                "order_amount": 0.0,
            }
        )

    # 4) 异常值：负金额、超 100,000 上限测试假单、未来时间戳 (4条 -> 应被异常拦截)
    rows.extend(
        [
            {
                "event_id": "EVT-DIRTY-NEG-1",
                "event_time": f"{end_date.isoformat()} 12:00:00",
                "user_id": "U01020",
                "channel": "小红书种草",
                "event_type": "pay",
                "product_id": "SKU-101",
                "product_name": "智能降噪蓝牙耳机 Pro",
                "category": "数码影音",
                "order_id": "ORD-DIRTY-1",
                "quantity": 1,
                "order_amount": -399.0,
            },
            {
                "event_id": "EVT-DIRTY-EXTREME-1",
                "event_time": f"{end_date.isoformat()} 12:30:00",
                "user_id": "U01021",
                "channel": "抖音直播",
                "event_type": "pay",
                "product_id": "SKU-108",
                "product_name": "运动骨传导防水耳机",
                "category": "数码影音",
                "order_id": "ORD-DIRTY-2",
                "quantity": 999,
                "order_amount": 888888.0,
            },
            {
                "event_id": "EVT-DIRTY-FUTURE-1",
                "event_time": "2099-01-01 00:00:00",
                "user_id": "U01022",
                "channel": "自然搜索",
                "event_type": "visit",
                "product_id": "",
                "product_name": "",
                "category": "",
                "order_id": "",
                "quantity": 0,
                "order_amount": 0.0,
            },
            {
                "event_id": "EVT-DIRTY-UNKNOWN-TYPE",
                "event_time": f"{end_date.isoformat()} 13:00:00",
                "user_id": "U01023",
                "channel": "自然搜索",
                "event_type": "hack_event",
                "product_id": "",
                "product_name": "",
                "category": "",
                "order_id": "",
                "quantity": 0,
                "order_amount": 0.0,
            },
        ]
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_csv(output_path, index=False, encoding="utf-8-sig")
    return {
        "output_path": str(output_path),
        "total_raw_rows": len(df),
        "date_range": f"{start_date.isoformat()} ~ {end_date.isoformat()}",
        "injected_anomaly_drop_day": anomaly_drop_day.isoformat(),
        "injected_anomaly_spike_day": anomaly_spike_day.isoformat(),
    }


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "data" / "sample_operations_data.csv"
    info = generate_synthetic_csv(target)
    print(f"[模拟数据生成完成] {info}")
