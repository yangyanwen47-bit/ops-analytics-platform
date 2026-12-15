# 运营数据分析与自动周报平台 (OpsPulse)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.111%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.36%2B-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io/)
[![Pytest](https://img.shields.io/badge/Tested_with-pytest-0A9EDC?logo=pytest&logoColor=white)](https://docs.pytest.org/)
[![Live Demo](https://img.shields.io/badge/Live_Demo-Streamlit_Cloud-FF4B4B?logo=streamlit&logoColor=white)](https://yyw-ops-analytics.streamlit.app/)

> 🌐 **在线交互演示 (Live Demo)**：https://yyw-ops-analytics.streamlit.app/  
> 🔐 **演示账号**：管理员（读写）`admin` / `admin123` ｜ 分析师（只读）`analyst` / `analyst123`

> 一套面向增长与电商运营场景的**全栈数据工程闭环平台**：上传或接入多渠道业务数据后，自动完成**三阶段数据清洗审计、统一口径指标计算、多维交互可视化看板、同比环比/阈值/Z-Score 智能异常检测**，并基于定时调度自动产出**绑定数据快照哈希的可追溯 Markdown/PDF 周报**与邮件/Webhook 推送。

---

## 一、项目背景与解决痛点

在中小型互联网与零售增长团队的日常运营中，普遍存在三大数据工程痛点：
1. **手工洗数黑盒且易错**：多渠道导出的 CSV 经常混杂缺失主键、重复上报、负金额错单或测试大单，Excel 手工处理无法留下可审计的清洗日志。
2. **指标口径“同名不同义”**：不同分析师计算的客单价（AOV vs ARPPU）、转化率（次数 vs 独立 UV）、留存率（未到期窗口是否纳入分母）口径不一，周会频繁陷入核数争议。
3. **异动发现滞后与周报重复劳动**：缺少剔除周末季节性干扰的自动化异常监控，且每周一耗费大量人力拼装周报图表。

本平台通过 **FastAPI + SQLAlchemy + pandas + Streamlit + PostgreSQL** 构建标准化数据管道，将计算逻辑纯函数化并实现 `pytest` 高覆盖测试验证。

---

## 二、系统架构图

```mermaid
flowchart LR
    subgraph Client["交互与消费层"]
        UI["Streamlit 可视化看板\n(趋势/漏斗/留存/Top商品)"]
        Swagger["Swagger OpenAPI\n(/docs 接口调试)"]
        PushTarget["企业微信/飞书 Webhook\n& SMTP 邮件(PDF附件)"]
    end

    subgraph Backend["FastAPI 服务与调度层"]
        Auth["JWT RBAC 权限守卫\n(admin 读写 / analyst 只读)"]
        Cron["APScheduler 定时引擎\n(每周一 08:30 自动触发)"]
        API["RESTful API 路由组\n(/auth, /data, /analytics, /reports)"]
    end

    subgraph Engine["纯函数核心数据引擎 (100% 可测试)"]
        Cleaner["三阶段数据清洗管道\n(缺失填充/主键去重/异常拦截)"]
        Registry["统一指标口径注册表\n(Metric Governance v1.0.0)"]
        Metrics["pandas 指标计算引擎\n(KPI/漏斗/Cohort留存/商品榜)"]
        Anomaly["多规则异常检测引擎\n(周同比WoW/日环比DoD/红线/Z-Score)"]
        Reporter["可追溯周报渲染器\n(SHA-256快照指纹 + MD/PDF导出)"]
    end

    subgraph Storage["持久化存储层"]
        DB[("PostgreSQL 16\n(本地支持 SQLite 零依赖启动)")]
        FS[("周报归档文件库\n(.md & .pdf)")]
    end

    UI <-->|"Bearer JWT"| API
    Swagger <--> API
    API --> Auth
    Auth --> Cleaner & Metrics & Anomaly & Reporter
    Cron --> Reporter
    Reporter --> PushTarget
    Cleaner & Anomaly & Reporter <--> DB
    Metrics <--> DB
    Reporter --> FS
```

---

## 三、数据库 ER 图

```mermaid
erDiagram
    USER_ACCOUNTS {
        int id PK
        string username UK "登录账号"
        string password_hash "PBKDF2加盐哈希"
        string role "admin | analyst"
        boolean is_active
        datetime created_at
    }

    CLEANING_LOGS {
        int id PK
        string batch_id UK "清洗批次唯一追踪号"
        string source_filename "来源CSV文件名"
        boolean is_synthetic "是否为模拟测试数据"
        int raw_rows "原始总行数"
        int valid_rows "有效入库行数"
        int missing_dropped "关键字段缺失剔除数"
        int missing_filled "非关键字段默认值填充数"
        int duplicates_removed "event_id重复剔除数"
        int outliers_removed "异常金额/未来时间拦截数"
        text rules_detail_json "清洗规则细分计数JSON"
        string operator "执行人"
        datetime created_at
    }

    OPERATION_EVENTS {
        int id PK
        string batch_id FK "关联清洗批次"
        string event_id UK "全局唯一行为事件ID"
        datetime event_time "事件发生精确时间"
        date event_date "事件日期(索引)"
        string user_id "用户唯一标识(索引)"
        string channel "获客渠道(索引)"
        string event_type "visit|view|cart|order|pay"
        string product_id "商品SKU编码"
        string product_name "商品名称"
        string category "商品品类"
        string order_id "订单号(pay事件必填)"
        int quantity "购买件数"
        float order_amount "实付订单金额"
        boolean is_synthetic "模拟数据标识"
    }

    ANOMALY_RECORDS {
        int id PK
        date metric_date "异常发生日期"
        string channel "ALL 或细分渠道名"
        string metric_name "GMV | conversion_rate"
        float current_value "当日实际值"
        float baseline_value "对比基线值"
        float change_pct "偏离百分比"
        string rule_triggered "WoW|DoD|THRESHOLD|ZSCORE"
        string severity "HIGH | MEDIUM"
        text description "可读诊断描述"
        datetime detected_at
    }

    WEEKLY_REPORTS {
        int id PK
        string report_code UK "周报唯一编号"
        date period_start "统计起始日"
        date period_end "统计截止日"
        string metric_version "指标口径版本号"
        string data_snapshot_hash "SHA-256数据快照指纹"
        text summary_json "核心KPI快照JSON"
        text markdown_content "周报Markdown正文"
        string markdown_path "MD文件落盘路径"
        string pdf_path "PDF文件落盘路径"
        string notify_status "邮件与Webhook推送状态"
        string generated_by "scheduler 或管理员账号"
        datetime created_at
    }

    CLEANING_LOGS ||--o{ OPERATION_EVENTS : "batch_id 批次溯源"
    USER_ACCOUNTS ||--o{ CLEANING_LOGS : "operator 操作审计"
    USER_ACCOUNTS ||--o{ WEEKLY_REPORTS : "generated_by 触发归档"
```

---

## 四、快速启动方式

### 方式 1：本地零依赖一键启动（无需安装 PostgreSQL / Docker，开箱即用）

默认自动使用本地 `SQLite` 数据库并自动导入清洗内置的模拟运营数据集：

```bash
# 1. 进入项目目录并创建虚拟环境
cd ops-analytics-platform
python -m venv .venv

# Windows 激活
.venv\Scripts\activate
# macOS / Linux 激活
# source .venv/bin/activate

# 2. 安装依赖
pip install -r requirements.txt

# 3. 一键启动 FastAPI 后端 (8000) + Streamlit 看板 (8501)
python run_local.py
```

启动后访问：
- **可视化看板**：`http://127.0.0.1:8501`
- **Swagger API 文档**：`http://127.0.0.1:8000/docs`
- **内置演示账号**：
  - 管理员（读写权限）：`admin` / `admin123`
  - 分析师（只读权限）：`analyst` / `analyst123`

### 方式 2：Docker Compose 容器化全栈启动（PostgreSQL 16 + FastAPI + Streamlit）

```bash
cd ops-analytics-platform
cp .env.example .env
docker compose up -d --build
```

容器编排内置 `pg_isready` 与 FastAPI `/health` 健康检查依赖链，自动按序完成数据库就绪、表结构初始化、模拟数据清洗入库与定时周报调度器挂载。

---

## 五、RESTful 接口文档速览

完整 OpenAPI 交互规范可在启动后访问 `GET /docs`。核心接口如下：

| 模块 | 方法与路径 | 最低角色权限 | 功能说明 |
| :--- | :--- | :---: | :--- |
| **认证鉴权** | `POST /api/v1/auth/login` | 公开 | OAuth2 表单登录，返回 Bearer JWT 与角色声明 |
| **认证鉴权** | `GET /api/v1/auth/me` | `analyst` | 查询当前登录用户信息与角色 |
| **数据接入** | `POST /api/v1/data/upload-csv` | **`admin`** | 上传业务 CSV（支持 UTF-8/GBK），执行三阶段清洗、记录日志并刷新异常表 |
| **数据接入** | `POST /api/v1/data/reload-sample` | **`admin`** | 一键重置并清洗内置模拟业务数据集 |
| **数据接入** | `GET /api/v1/data/cleaning-logs` | `analyst` | 查询历史清洗批次审计日志与脏数据剔除明细 |
| **数据接入** | `GET /api/v1/data/metadata` | `analyst` | 获取库内有效事件数、起止日期及渠道枚举 |
| **指标与异常** | `GET /api/v1/analytics/definitions` | `analyst` | 获取统一指标口径字典与当前口径版本号 |
| **指标与异常** | `GET /api/v1/analytics/kpi` | `analyst` | 获取指定日期/渠道的 KPI 汇总及上一等长周期环比 |
| **指标与异常** | `GET /api/v1/analytics/trends` | `analyst` | 获取按日或按日+渠道的 GMV/订单/客单价/转化率序列 |
| **指标与异常** | `GET /api/v1/analytics/funnel` | `analyst` | 获取 `visit -> view -> cart -> order -> pay` 五级漏斗数据 |
| **指标与异常** | `GET /api/v1/analytics/retention` | `analyst` | 获取新增用户 Cohort 次日/3日/7日留存矩阵 |
| **指标与异常** | `GET /api/v1/analytics/top-products` | `analyst` | 获取按 GMV 排序的 Top N 热销商品榜单 |
| **指标与异常** | `GET /api/v1/analytics/anomalies` | `analyst` | 查询同比环比、转化率阈值与 Z-Score 异常告警列表 |
| **自动周报** | `POST /api/v1/reports/generate` | **`admin`** | 手动触发生成指定窗口 Markdown/PDF 周报并支持即时推送 |
| **自动周报** | `GET /api/v1/reports` | `analyst` | 查询历史归档周报列表（含快照指纹与推送状态） |
| **自动周报** | `GET /api/v1/reports/{code}/download/{fmt}` | `analyst` | 下载归档的 `.md` 或 `.pdf` 物理周报文件 |

---

## 六、核心指标口径说明（摘要）

详细版请查阅 [`docs/metrics_dictionary.md`](docs/metrics_dictionary.md)：

1. **GMV（成交总额）**：清洗后 `event_type = 'pay'` 的有效支付事件 `order_amount` 总和（单位：元）。
2. **订单数（Paid Orders）**：`event_type = 'pay'` 的去重 `order_id` 数量。
3. **客单价（AOV & ARPPU）**：`AOV = GMV / Paid Orders`（笔单价）；`ARPPU = GMV / DISTINCT Pay User`（单付费用户价值），分母为 0 时安全返回 `0.0`。
4. **转化率（Pay Conversion Rate）**：`DISTINCT Pay User / DISTINCT Visit User`，配套五级 UV 漏斗拆解各环节流失。
5. **留存率（Cohort Retention Rate）**：按用户首次活跃日划分新增队列，计算 `+1日 / +3日 / +7日` 回访活跃占比；**未满 N 天观察窗口的队列自动标记为未到期 (`None`)，不拉低留存均值**。

---

## 七、运行自动化测试

```bash
pytest --cov=app --cov-report=term-missing
```

测试套件涵盖：
- `tests/test_cleaning.py`：缺失值剔除与填充、重复 `event_id` 最新状态保留、负金额/超上限/未来时间/无单号支付拦截。
- `tests/test_metrics.py`：手算级校验 GMV/订单数/AOV/ARPPU/转化率/留存窗口成熟度/Top 商品占比及空表除零保护。
- `tests/test_anomaly.py`：校验周同比下跌告警、转化率红线告警及 7 日滑动窗口 Z-Score 爆量识别。
- `tests/test_api_and_report.py`：端到端校验 JWT 登录、`analyst` 只读权限 `403` 拦截、`admin` 上传清洗与 Markdown/PDF 周报导出下载。

---

## 八、配套工程文档

- 📘 [统一指标口径治理规范](docs/metrics_dictionary.md)
- 🚀 [在线 Demo 零成本部署与云服务器容器部署指南](docs/deployment_and_online_demo.md)
- 🎤 [10 分钟面试现场演示脚本](docs/demo_10min_script.md)
- 📄 [内置模拟数据集说明：`data/sample_operations_data.csv`](data/sample_operations_data.csv)（明确标注模拟数据，含刻意注入的脏数据与异动样本）
- 📑 [真实代码运行产出的示例周报：`examples/sample_weekly_report.md`](examples/sample_weekly_report.md)
