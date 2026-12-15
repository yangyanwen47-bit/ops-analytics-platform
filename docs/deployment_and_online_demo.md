# 在线 Demo 部署说明（支持零成本简历在线演示 & 生产级容器部署）

本项目在架构上支持**云端单容器直连模式**与**前后端分离 + PostgreSQL 容器编排模式**，可根据面试展示或企业生产场景自由选择。

---

## 方案一：Streamlit Community Cloud 零成本在线 Demo（推荐写进简历，3 分钟上线）

无需购买服务器，直接绑定 GitHub 仓库即可获得永久免费的 HTTPS 在线演示链接（如 `https://ops-analytics-demo.streamlit.app`）。

### 部署步骤
1. 将本项目推送至你的个人公开 GitHub 仓库。
2. 登录 [Streamlit Community Cloud](https://share.streamlit.io/)，点击 **Create app**。
3. 选择你的仓库与分支（`main`），设置主入口文件路径：
   ```text
   dashboard/streamlit_app.py
   ```
4. 点击 **Advanced settings -> Secrets / Environment Variables**，填入：
   ```toml
   STANDALONE_MODE = "true"
   ADMIN_USERNAME = "admin"
   ADMIN_PASSWORD = "admin123"
   ANALYST_USERNAME = "analyst"
   ANALYST_PASSWORD = "analyst123"
   ```
   *(注：若在 Linux 容器内导出中文 PDF，可在仓库根目录额外添加一行含 `fonts-wqy-zenhei` 的 `packages.txt`，Streamlit Cloud 会自动通过 apt 安装中文字体。)*
5. 点击 **Deploy**！首次启动时系统会自动初始化 SQLite、内置管理员/分析师账号并自动完成内置模拟业务数据的三阶段清洗与异常检测，面试官点开链接即可直接交互体验。

---

## 方案二：Docker Compose 全栈生产部署（云服务器 / 本地容器化）

完整运行 **PostgreSQL 16 + FastAPI (Uvicorn + APScheduler) + Streamlit** 三容器拓扑。

### 1. 配置环境变量
```bash
cp .env.example .env
# 按需编辑 .env 中的 POSTGRES_PASSWORD、JWT_SECRET_KEY、WEBHOOK_URL 或 SMTP 邮件配置
```

### 2. 一键构建并后台启动
```bash
docker compose up -d --build
```

### 3. 服务访问地址与健康检查
- **可视化运营看板 (Streamlit)**：`http://<服务器IP>:8501`
- **后端交互式接口文档 (Swagger UI)**：`http://<服务器IP>:8000/docs`
- **服务存活探针**：`curl http://<服务器IP>:8000/health`

### 4. 查看定时调度与清洗日志
```bash
docker compose logs -f api
```

---

## 方案三：Render / Railway 云平台全栈托管

1. 在 Render / Railway 新建一个托管 **PostgreSQL** 实例，复制其 `DATABASE_URL`（注意将前缀 `postgres://` 调整为 `postgresql+psycopg2://`）。
2. 新建 **Web Service (API)**：使用仓库根目录 `Dockerfile`，环境变量注入 `DATABASE_URL` 与 `JWT_SECRET_KEY`，暴露端口 `8000`。
3. 新建 **Web Service (Dashboard)**：同样使用根目录 `Dockerfile`，将启动命令覆盖为：
   ```bash
   streamlit run dashboard/streamlit_app.py --server.address=0.0.0.0 --server.port=$PORT --server.headless=true
   ```
   并设置环境变量 `API_BASE_URL=https://<你的API服务域名>`。
