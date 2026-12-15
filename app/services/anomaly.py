"""指标异常检测引擎.

结合三类互补规则输出结构化异常列表：
1. 环比/同比突变告警：
   - 日环比 (DoD, Day-over-Day)：单日 GMV 较前一日跌幅超过阈值（默认 -25%）
   - 周同比 (WoW, Day-of-Week YoY/WoW)：单日 GMV 较上周同星期跌幅超过阈值（默认 -20%，消除周末波峰自然回落误报）
2. 业务固定阈值告警：
   - 单日整体支付转化率低于安全红线（默认 < 3.0%）
3. 统计滑动窗口告警：
   - 基于前 7 日滑动均值与标准差计算 Z-Score，捕捉双向剧烈波动（默认 |Z| >= 2.2）
"""
from dataclasses import dataclass, asdict
from datetime import date
import pandas as pd

from app.services.metrics import calculate_daily_trends


@dataclass
class AnomalyConfig:
    """异常检测参数配置."""

    dod_drop_threshold: float = -0.25
    wow_drop_threshold: float = -0.20
    min_conversion_rate: float = 0.03
    zscore_threshold: float = 2.2


@dataclass
class DetectedAnomaly:
    """单条检测出的异常告警结构."""

    metric_date: date
    channel: str
    metric_name: str
    current_value: float
    baseline_value: float
    change_pct: float
    rule_triggered: str
    severity: str
    description: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["metric_date"] = self.metric_date.isoformat()
        return d


def _evaluate_series_anomalies(
    daily_df: pd.DataFrame,
    channel_label: str,
    cfg: AnomalyConfig,
) -> list[DetectedAnomaly]:
    """对单一维度（全站或单渠道）按日时间序列执行多规则异常扫描."""
    if daily_df.empty:
        return []

    s = daily_df.sort_values("metric_date").reset_index(drop=True).copy()
    s["prev_1d_gmv"] = s["gmv"].shift(1)
    s["prev_7d_gmv"] = s["gmv"].shift(7)
    # 前7日滑动窗口（不含当日，防止异常点污染自身基线）
    s["roll_mean_7"] = s["gmv"].shift(1).rolling(window=7, min_periods=5).mean()
    s["roll_std_7"] = s["gmv"].shift(1).rolling(window=7, min_periods=5).std()

    anomalies: list[DetectedAnomaly] = []

    for _, row in s.iterrows():
        m_date: date = row["metric_date"]
        gmv = float(row["gmv"])
        conv = float(row["conversion_rate"])
        visit_uv = int(row["visit_uv"])

        # 规则 1：周同比 (与上周同日对比，优先级最高，消除周日->周一自然季节性回落干扰)
        prev_7d = row["prev_7d_gmv"]
        wow_flagged = False
        if pd.notna(prev_7d) and float(prev_7d) > 0:
            wow_change = (gmv - float(prev_7d)) / float(prev_7d)
            if wow_change <= cfg.wow_drop_threshold:
                wow_flagged = True
                severity = "HIGH" if wow_change <= cfg.wow_drop_threshold * 1.5 else "MEDIUM"
                anomalies.append(
                    DetectedAnomaly(
                        metric_date=m_date,
                        channel=channel_label,
                        metric_name="GMV",
                        current_value=round(gmv, 2),
                        baseline_value=round(float(prev_7d), 2),
                        change_pct=round(wow_change, 4),
                        rule_triggered="WoW_DROP_ALERT",
                        severity=severity,
                        description=(
                            f"[{channel_label}] {m_date} GMV ({gmv:,.2f}元) 较上周同日 "
                            f"({float(prev_7d):,.2f}元) 下跌 {abs(wow_change)*100:.1f}%，触发周同比阈值告警"
                        ),
                    )
                )

        # 规则 2：日环比骤降告警
        prev_1d = row["prev_1d_gmv"]
        if pd.notna(prev_1d) and float(prev_1d) > 0:
            dod_change = (gmv - float(prev_1d)) / float(prev_1d)
            # 若已有周同比数据且周同比平稳（跌幅未超 10%），说明属于正常周一季节性回落，抑制误报；否则告警
            is_seasonal_monday = (
                pd.notna(prev_7d)
                and float(prev_7d) > 0
                and ((gmv - float(prev_7d)) / float(prev_7d)) > -0.10
            )
            if dod_change <= cfg.dod_drop_threshold and not is_seasonal_monday and not wow_flagged:
                severity = "HIGH" if dod_change <= cfg.dod_drop_threshold * 1.4 else "MEDIUM"
                anomalies.append(
                    DetectedAnomaly(
                        metric_date=m_date,
                        channel=channel_label,
                        metric_name="GMV",
                        current_value=round(gmv, 2),
                        baseline_value=round(float(prev_1d), 2),
                        change_pct=round(dod_change, 4),
                        rule_triggered="DoD_DROP_ALERT",
                        severity=severity,
                        description=(
                            f"[{channel_label}] {m_date} GMV ({gmv:,.2f}元) 较前一日 "
                            f"({float(prev_1d):,.2f}元) 骤降 {abs(dod_change)*100:.1f}%，触发日环比告警"
                        ),
                    )
                )

        # 规则 3：转化率跌破安全阈值红线（要求当日至少有 30 UV 样本量避免小样本噪声）
        if visit_uv >= 30 and conv < cfg.min_conversion_rate:
            diff_pct = (conv - cfg.min_conversion_rate) / cfg.min_conversion_rate
            anomalies.append(
                DetectedAnomaly(
                    metric_date=m_date,
                    channel=channel_label,
                    metric_name="conversion_rate",
                    current_value=round(conv, 4),
                    baseline_value=round(cfg.min_conversion_rate, 4),
                    change_pct=round(diff_pct, 4),
                    rule_triggered="THRESHOLD_MIN_CONVERSION",
                    severity="HIGH" if conv < cfg.min_conversion_rate * 0.7 else "MEDIUM",
                    description=(
                        f"[{channel_label}] {m_date} 支付转化率仅为 {conv*100:.2f}% "
                        f"(访问UV={visit_uv})，低于阈值红线 {cfg.min_conversion_rate*100:.2f}%"
                    ),
                )
            )

        # 规则 4：7日滑动窗口 Z-Score 统计异常（捕捉异常暴涨或未被同比覆盖的突变）
        r_mean = row["roll_mean_7"]
        r_std = row["roll_std_7"]
        if pd.notna(r_mean) and pd.notna(r_std) and float(r_std) > 1e-6 and float(r_mean) > 0:
            z_score = (gmv - float(r_mean)) / float(r_std)
            if z_score >= cfg.zscore_threshold:
                change_pct = (gmv - float(r_mean)) / float(r_mean)
                anomalies.append(
                    DetectedAnomaly(
                        metric_date=m_date,
                        channel=channel_label,
                        metric_name="GMV",
                        current_value=round(gmv, 2),
                        baseline_value=round(float(r_mean), 2),
                        change_pct=round(change_pct, 4),
                        rule_triggered="ZSCORE_SPIKE_ALERT",
                        severity="MEDIUM",
                        description=(
                            f"[{channel_label}] {m_date} GMV ({gmv:,.2f}元) 显著高于近7日均值 "
                            f"({float(r_mean):,.2f}元, Z={z_score:.2f})，建议复盘爆量活动归因"
                        ),
                    )
                )

    return anomalies


def detect_anomalies(
    full_df: pd.DataFrame,
    start_date: date | None = None,
    end_date: date | None = None,
    include_channels: bool = True,
    config: AnomalyConfig | None = None,
) -> list[DetectedAnomaly]:
    """对全局及各细分渠道执行异常检测，按日期降序与严重等级排序输出."""
    if full_df.empty:
        return []

    cfg = config or AnomalyConfig()
    all_trends = calculate_daily_trends(full_df, by_channel=False)
    if not all_trends:
        return []

    overall_df = pd.DataFrame(all_trends)
    overall_df["metric_date"] = pd.to_datetime(overall_df["date"]).dt.date
    detected = _evaluate_series_anomalies(overall_df, "ALL", cfg)

    if include_channels:
        ch_trends = calculate_daily_trends(full_df, by_channel=True)
        if ch_trends:
            ch_df = pd.DataFrame(ch_trends)
            ch_df["metric_date"] = pd.to_datetime(ch_df["date"]).dt.date
            for channel_name, group in ch_df.groupby("channel"):
                detected.extend(_evaluate_series_anomalies(group, str(channel_name), cfg))

    if start_date is not None:
        detected = [a for a in detected if a.metric_date >= start_date]
    if end_date is not None:
        detected = [a for a in detected if a.metric_date <= end_date]

    severity_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    detected.sort(key=lambda x: (-x.metric_date.toordinal(), severity_rank.get(x.severity, 9)))
    return detected
