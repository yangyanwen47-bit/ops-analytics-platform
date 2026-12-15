# ==============================================================================
# 运营数据分析与自动周报平台 - 生产级多服务复用镜像 (FastAPI & Streamlit)
# ==============================================================================
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 安装 Linux 中文字体 (文泉驿正黑) 与基础健康检查工具，确保 PDF 周报中文排版正常渲染
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-wqy-zenhei \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

# 预创建数据与周报落盘目录
RUN mkdir -p /app/data /app/reports_output

EXPOSE 8000 8501

# 默认启动 FastAPI 后端；docker-compose 中 dashboard 服务会覆盖 command 启动 Streamlit
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
