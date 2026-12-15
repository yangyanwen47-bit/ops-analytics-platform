"""本地一键启动脚本 (同时启动 FastAPI 后端与 Streamlit 可视化看板).

用法：
    python run_local.py
"""
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent


def main() -> None:
    sample_csv = ROOT / "data" / "sample_operations_data.csv"
    if not sample_csv.exists():
        print("==> 正在生成内置模拟运营数据集...")
        subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_sample_data.py")], check=True)

    print("==> 启动 FastAPI 后端服务: http://127.0.0.1:8000 (Swagger 文档: http://127.0.0.1:8000/docs)")
    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=str(ROOT),
    )

    time.sleep(2.5)
    print("==> 启动 Streamlit 可视化看板: http://127.0.0.1:8501")
    ui_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            str(ROOT / "dashboard" / "streamlit_app.py"),
            "--server.port",
            "8501",
        ],
        cwd=str(ROOT),
    )

    try:
        api_proc.wait()
        ui_proc.wait()
    except KeyboardInterrupt:
        print("\n==> 正在关闭服务...")
        ui_proc.terminate()
        api_proc.terminate()


if __name__ == "__main__":
    main()
