"""可追溯自动周报生成器（同时产出结构化摘要、Markdown 与排版 PDF 文件）."""
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
from fpdf import FPDF
import pandas as pd

from app.services.anomaly import AnomalyConfig, detect_anomalies
from app.services.metrics import (
    calculate_daily_trends,
    calculate_funnel,
    calculate_kpi_summary,
    calculate_top_products,
)
from app.services.metrics_definitions import METRIC_VERSION

# 跨平台中文字体候选路径（Windows / Linux Docker / macOS）
CANDIDATE_CJK_FONTS = [
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
]


def _compute_snapshot_hash(df: pd.DataFrame, start_date: date, end_date: date) -> str:
    """对统计窗口内的有效事件集生成 SHA-256 数据快照指纹，确保周报数据 100% 可审计追溯."""
    if df.empty:
        raw = f"EMPTY|{start_date}|{end_date}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]

    sub = df.copy()
    sub["event_date"] = pd.to_datetime(sub["event_date"]).dt.date
    sub = sub[(sub["event_date"] >= start_date) & (sub["event_date"] <= end_date)]
    digest_str = (
        f"rows={len(sub)}|gmv={sub['order_amount'].sum():.2f}|"
        f"min_id={sub['event_id'].min()}|max_id={sub['event_id'].max()}|ver={METRIC_VERSION}"
    )
    return hashlib.sha256(digest_str.encode("utf-8")).hexdigest()[:16]


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "N/A (无基期数据)"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val * 100:.2f}%"


def _export_pdf_from_report(
    pdf_path: Path,
    report_code: str,
    summary: dict,
    funnel: list[dict],
    top_products: list[dict],
    anomalies: list[dict],
) -> None:
    """将周报核心内容渲染为整洁的 A4 PDF 文件."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    font_family = "Helvetica"
    cjk_ready = False
    for font_file in CANDIDATE_CJK_FONTS:
        if Path(font_file).exists():
            try:
                pdf.add_font("CJKFont", "", font_file)
                font_family = "CJKFont"
                cjk_ready = True
                break
            except Exception:  # noqa: BLE001
                continue

    def safe_txt(zh_text: str, en_fallback: str) -> str:
        return zh_text if cjk_ready else en_fallback

    pdf.set_font(font_family, size=16)
    pdf.cell(
        0,
        11,
        safe_txt(
            f"运营数据分析自动周报 ({report_code})",
            f"Operations Weekly Report ({report_code})",
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )

    pdf.set_font(font_family, size=9)
    synthetic_tag = (
        safe_txt(" [含模拟演示数据 Synthetic Data]", " [Contains Synthetic Demo Data]")
        if summary.get("has_synthetic_data")
        else ""
    )
    pdf.cell(
        0,
        7,
        safe_txt(
            f"统计周期: {summary['period_start']} ~ {summary['period_end']} | "
            f"口径版本: {summary['metric_version']} | 快照指纹: {summary['data_snapshot_hash']}{synthetic_tag}",
            f"Period: {summary['period_start']} ~ {summary['period_end']} | "
            f"Metric Ver: {summary['metric_version']} | Hash: {summary['data_snapshot_hash']}{synthetic_tag}",
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)

    # 一、核心 KPI 概览
    pdf.set_font(font_family, size=12)
    pdf.cell(0, 9, safe_txt("一、核心经营指标概览", "1. Executive KPI Summary"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(font_family, size=10)
    kpi_lines = [
        safe_txt(
            f"  - 成交总额 (GMV): {summary['gmv']:,.2f} 元  (周环比: {_fmt_pct(summary['gmv_wow_pct'])})",
            f"  - Total GMV: CNY {summary['gmv']:,.2f}  (WoW: {_fmt_pct(summary['gmv_wow_pct'])})",
        ),
        safe_txt(
            f"  - 已支付订单数: {summary['paid_orders']:,} 单  (周环比: {_fmt_pct(summary['orders_wow_pct'])})",
            f"  - Paid Orders: {summary['paid_orders']:,}  (WoW: {_fmt_pct(summary['orders_wow_pct'])})",
        ),
        safe_txt(
            f"  - 笔单价 (AOV): {summary['aov']:,.2f} 元 | 付费客单价 (ARPPU): {summary['arppu']:,.2f} 元",
            f"  - AOV: CNY {summary['aov']:,.2f} | ARPPU: CNY {summary['arppu']:,.2f}",
        ),
        safe_txt(
            f"  - 访问 UV: {summary['visit_uv']:,} 人 | 整体支付转化率: {summary['conversion_rate']*100:.2f}%",
            f"  - Visit UV: {summary['visit_uv']:,} | Pay Conversion Rate: {summary['conversion_rate']*100:.2f}%",
        ),
        safe_txt(
            f"  - 新增队列平均次日留存率: {summary['day1_retention_avg']*100:.2f}% | 7日留存率: {summary['day7_retention_avg']*100:.2f}%",
            f"  - Avg Cohort Retention: D1={summary['day1_retention_avg']*100:.2f}% | D7={summary['day7_retention_avg']*100:.2f}%",
        ),
    ]
    for line in kpi_lines:
        pdf.cell(0, 7, line, new_x="LMARGIN", new_y="NEXT")

    pdf.ln(3)
    # 二、全链路漏斗
    pdf.set_font(font_family, size=12)
    pdf.cell(0, 9, safe_txt("二、全链路转化漏斗", "2. Conversion Funnel"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(font_family, size=10)
    for step in funnel:
        pdf.cell(
            0,
            6.5,
            safe_txt(
                f"  - {step['step_label']}: {step['uv']:,} UV (环节转化 {step['step_conversion_rate']*100:.1f}%, 累计转化 {step['overall_conversion_rate']*100:.2f}%)",
                f"  - {step['step_code'].upper()}: {step['uv']:,} UV (Step {step['step_conversion_rate']*100:.1f}%, Overall {step['overall_conversion_rate']*100:.2f}%)",
            ),
            new_x="LMARGIN",
            new_y="NEXT",
        )

    pdf.ln(3)
    # 三、Top 5 商品
    pdf.set_font(font_family, size=12)
    pdf.cell(0, 9, safe_txt("三、热销商品 Top 5", "3. Top 5 Products by GMV"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(font_family, size=10)
    for prod in top_products[:5]:
        pdf.cell(
            0,
            6.5,
            safe_txt(
                f"  #{prod['rank']} {prod['product_name']} ({prod['product_id']}): GMV {prod['gmv']:,.2f} 元 | {prod['paid_orders']} 单 | 占比 {prod['gmv_share']*100:.1f}%",
                f"  #{prod['rank']} {prod['product_id']}: GMV CNY {prod['gmv']:,.2f} | Orders {prod['paid_orders']} | Share {prod['gmv_share']*100:.1f}%",
            ),
            new_x="LMARGIN",
            new_y="NEXT",
        )

    pdf.ln(3)
    # 四、异常检测与预警回顾
    pdf.set_font(font_family, size=12)
    pdf.cell(0, 9, safe_txt("四、周期内异常告警汇总", "4. Anomaly Alerts in Period"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(font_family, size=9.5)
    if not anomalies:
        pdf.cell(0, 7, safe_txt("  本周各项核心指标平稳，未触发阈值或同比环比异常。", "  No anomalies detected during this period."), new_x="LMARGIN", new_y="NEXT")
    else:
        for item in anomalies[:10]:
            pdf.multi_cell(
                0,
                6,
                safe_txt(
                    f"  [{item['severity']}] {item['description']}",
                    f"  [{item['severity']}] {item['metric_date']} | {item['channel']} | {item['metric_name']}={item['current_value']} (Base={item['baseline_value']}, {item['rule_triggered']})",
                ),
                new_x="LMARGIN",
                new_y="NEXT",
            )

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(pdf_path))


def build_weekly_report(
    full_df: pd.DataFrame,
    reports_dir: str,
    period_end: date | None = None,
    anomaly_config: AnomalyConfig | None = None,
) -> dict:
    """生成指定7天窗口的可追溯周报（同时写入 .md 与 .pdf 并返回元数据字典）."""
    if full_df.empty:
        end_d = period_end or date.today()
    else:
        max_d = pd.to_datetime(full_df["event_date"]).dt.date.max()
        end_d = period_end or max_d

    start_d = end_d - timedelta(days=6)
    snapshot_hash = _compute_snapshot_hash(full_df, start_d, end_d)
    ts_suffix = datetime.now().strftime("%H%M%S")
    report_code = f"WR-{start_d.strftime('%Y%m%d')}-{end_d.strftime('%Y%m%d')}-{ts_suffix}"

    kpi = calculate_kpi_summary(full_df, start_date=start_d, end_date=end_d)
    funnel = calculate_funnel(full_df, start_date=start_d, end_date=end_d)
    top_products = calculate_top_products(full_df, start_date=start_d, end_date=end_d, top_n=5)
    channel_trends = calculate_daily_trends(full_df, start_date=start_d, end_date=end_d, by_channel=True)
    anomalies_objs = detect_anomalies(
        full_df,
        start_date=start_d,
        end_date=end_d,
        include_channels=True,
        config=anomaly_config,
    )
    anomalies = [a.to_dict() for a in anomalies_objs]

    # 渠道周期汇总表现
    channel_ranking: list[dict] = []
    if channel_trends:
        ch_df = pd.DataFrame(channel_trends)
        ch_agg = (
            ch_df.groupby("channel", as_index=False)
            .agg(gmv=("gmv", "sum"), paid_orders=("paid_orders", "sum"), visit_uv=("visit_uv", "sum"))
            .sort_values("gmv", ascending=False)
        )
        for _, r in ch_agg.iterrows():
            channel_ranking.append(
                {
                    "channel": str(r["channel"]),
                    "gmv": round(float(r["gmv"]), 2),
                    "paid_orders": int(r["paid_orders"]),
                    "visit_uv": int(r["visit_uv"]),
                }
            )

    summary_payload = {
        "report_code": report_code,
        "period_start": start_d.isoformat(),
        "period_end": end_d.isoformat(),
        "metric_version": METRIC_VERSION,
        "data_snapshot_hash": snapshot_hash,
        "gmv": kpi["gmv"],
        "paid_orders": kpi["paid_orders"],
        "paid_users": kpi["paid_users"],
        "visit_uv": kpi["visit_uv"],
        "aov": kpi["aov"],
        "arppu": kpi["arppu"],
        "conversion_rate": kpi["conversion_rate"],
        "day1_retention_avg": kpi["day1_retention_avg"],
        "day7_retention_avg": kpi["day7_retention_avg"],
        "gmv_wow_pct": kpi["gmv_wow_pct"],
        "orders_wow_pct": kpi["orders_wow_pct"],
        "anomaly_count": len(anomalies),
        "has_synthetic_data": kpi["has_synthetic_data"],
    }

    synthetic_banner = (
        "\n> **数据来源声明**：本报告统计范围内包含系统内置的 `[模拟业务数据 / Synthetic Data]`，仅用于功能验证与分析演示，非真实生产经营流水。\n"
        if kpi["has_synthetic_data"]
        else ""
    )

    # 组装 Markdown 正文
    md_lines = [
        f"# 运营数据分析自动周报（{start_d.isoformat()} 至 {end_d.isoformat()}）",
        synthetic_banner,
        "## 0. 审计溯源元数据",
        f"- **周报编号**：`{report_code}`",
        f"- **统计区间**：`{start_d.isoformat()}` ~ `{end_d.isoformat()}`（共 7 天）",
        f"- **指标口径版本**：`{METRIC_VERSION}`",
        f"- **数据快照哈希**：`{snapshot_hash}`",
        f"- **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`",
        "",
        "## 1. 核心经营 KPI 概览",
        "| 指标名称 | 本周数值 | 上周环比 (WoW) | 口径说明 |",
        "| :--- | :---: | :---: | :--- |",
        f"| **成交总额 (GMV)** | ¥{kpi['gmv']:,.2f} | {_fmt_pct(kpi['gmv_wow_pct'])} | 已支付有效订单实付总额 |",
        f"| **已支付订单数** | {kpi['paid_orders']:,} 单 | {_fmt_pct(kpi['orders_wow_pct'])} | 去重有效支付订单数 |",
        f"| **笔单价 (AOV)** | ¥{kpi['aov']:,.2f} | - | GMV / 已支付订单数 |",
        f"| **付费客单价 (ARPPU)** | ¥{kpi['arppu']:,.2f} | - | GMV / 去重支付用户数 |",
        f"| **独立访客数 (Visit UV)** | {kpi['visit_uv']:,} 人 | - | 周期内访问首页去重用户数 |",
        f"| **整体支付转化率** | {kpi['conversion_rate']*100:.2f}% | - | 支付 UV / 访问 UV |",
        f"| **平均次日留存率 (D1)** | {kpi['day1_retention_avg']*100:.2f}% | - | 新增队列 +1 日活跃占比 |",
        f"| **平均7日留存率 (D7)** | {kpi['day7_retention_avg']*100:.2f}% | - | 新增队列 +7 日活跃占比 |",
        "",
        "## 2. 渠道贡献排行",
        "| 渠道名称 | 周期 GMV | 支付订单数 | 累计日均访问 UV (人次) |",
        "| :--- | :---: | :---: | :---: |",
    ]
    if channel_ranking:
        for ch in channel_ranking:
            md_lines.append(
                f"| {ch['channel']} | ¥{ch['gmv']:,.2f} | {ch['paid_orders']:,} 单 | {ch['visit_uv']:,} |"
            )
    else:
        md_lines.append("| 暂无数据 | ¥0.00 | 0 | 0 |")

    md_lines.extend(
        [
            "",
            "## 3. 全链路转化漏斗",
            "| 漏斗阶段 | 独立用户数 (UV) | 相邻环节转化率 | 累计整体转化率 |",
            "| :--- | :---: | :---: | :---: |",
        ]
    )
    for step in funnel:
        md_lines.append(
            f"| {step['step_label']} | {step['uv']:,} | {step['step_conversion_rate']*100:.2f}% | {step['overall_conversion_rate']*100:.2f}% |"
        )

    md_lines.extend(
        [
            "",
            "## 4. Top 5 热销商品榜单",
            "| 排名 | 商品编号 | 商品名称 | 品类 | 成交额 (GMV) | 成交单数 | GMV 占比 |",
            "| :---: | :--- | :--- | :--- | :---: | :---: | :---: |",
        ]
    )
    if top_products:
        for p in top_products:
            md_lines.append(
                f"| #{p['rank']} | `{p['product_id']}` | {p['product_name']} | {p['category']} | ¥{p['gmv']:,.2f} | {p['paid_orders']:,} | {p['gmv_share']*100:.1f}% |"
            )
    else:
        md_lines.append("| - | - | 暂无成交商品 | - | ¥0.00 | 0 | 0.0% |")

    md_lines.extend(
        [
            "",
            f"## 5. 异常检测与风险预警（共检出 {len(anomalies)} 项）",
        ]
    )
    if not anomalies:
        md_lines.append("- 本统计周期内各渠道 GMV 与转化率运行平稳，未触发同比、环比或阈值告警。")
    else:
        for a in anomalies:
            badge = "🔴 [高危 HIGH]" if a["severity"] == "HIGH" else "🟠 [关注 MEDIUM]"
            md_lines.append(f"- {badge} `{a['rule_triggered']}` — {a['description']}")

    markdown_content = "\n".join(md_lines) + "\n"

    out_dir = Path(reports_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{report_code}.md"
    pdf_path = out_dir / f"{report_code}.pdf"

    md_path.write_text(markdown_content, encoding="utf-8")
    _export_pdf_from_report(
        pdf_path=pdf_path,
        report_code=report_code,
        summary=summary_payload,
        funnel=funnel,
        top_products=top_products,
        anomalies=anomalies,
    )

    return {
        "report_code": report_code,
        "period_start": start_d,
        "period_end": end_d,
        "metric_version": METRIC_VERSION,
        "data_snapshot_hash": snapshot_hash,
        "summary_json": json.dumps(summary_payload, ensure_ascii=False),
        "summary": summary_payload,
        "markdown_content": markdown_content,
        "markdown_path": str(md_path),
        "pdf_path": str(pdf_path),
    }
