"""一键产出仓库内置的模拟数据集与真实代码计算生成的示例周报 (Markdown + PDF)."""
from datetime import datetime
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
from app.services.cleaning import clean_operations_dataframe
from app.services.report_generator import build_weekly_report
from scripts.generate_sample_data import generate_synthetic_csv


def main() -> None:
    csv_path = ROOT / "data" / "sample_operations_data.csv"
    gen_info = generate_synthetic_csv(csv_path)
    print(f"1. 模拟数据生成完毕: {gen_info}")

    raw_df = pd.read_csv(csv_path)
    cleaned_df, audit = clean_operations_dataframe(
        raw_df,
        source_filename=csv_path.name,
        is_synthetic=True,
        reference_now=datetime(2026, 12, 15, 12, 0, 0),
    )
    print(f"2. 三阶段数据清洗审计结果: {audit.to_dict()}")

    examples_dir = ROOT / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    built = build_weekly_report(
        full_df=cleaned_df,
        reports_dir=str(ROOT / "reports_output"),
    )

    md_dest = examples_dir / "sample_weekly_report.md"
    pdf_dest = examples_dir / "sample_weekly_report.pdf"
    shutil.copy2(built["markdown_path"], md_dest)
    shutil.copy2(built["pdf_path"], pdf_dest)
    print(f"3. 示例周报已导出至: {md_dest} 及 {pdf_dest}")


if __name__ == "__main__":
    main()
