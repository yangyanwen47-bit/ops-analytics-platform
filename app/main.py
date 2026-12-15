"""FastAPI 应用主入口与 APScheduler 定时周报调度生命周期."""
from contextlib import asynccontextmanager
import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes_analytics import router as analytics_router
from app.api.routes_auth import router as auth_router
from app.api.routes_data import router as data_router
from app.api.routes_reports import router as reports_router
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine
from app.services.repository import (
    bootstrap_sample_data_if_empty,
    ensure_default_users,
    generate_and_persist_weekly_report,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("ops_analytics")


def _scheduled_weekly_report_job() -> None:
    """定时任务回调：自动生成最新 7 日周报并执行配置的邮件与 Webhook 推送."""
    logger.info("APScheduler 定时触发自动周报生成任务...")
    db = SessionLocal()
    try:
        report = generate_and_persist_weekly_report(
            db=db,
            generated_by="cron_scheduler",
            push_webhook=True,
            push_email=True,
        )
        logger.info("定时周报生成完毕: %s (%s)", report.report_code, report.notify_status)
    except Exception as exc:  # noqa: BLE001
        logger.exception("定时周报生成异常: %s", exc)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """应用启动初始化表结构、默认角色账号、内置模拟数据以及定时调度器."""
    settings = get_settings()
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        ensure_default_users(db)
        loaded = bootstrap_sample_data_if_empty(db)
        if loaded:
            logger.info("首次启动已自动清洗并载入内置模拟订单数据")
    finally:
        db.close()

    scheduler: BackgroundScheduler | None = None
    if settings.ENABLE_SCHEDULER:
        scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
        scheduler.add_job(
            _scheduled_weekly_report_job,
            trigger=CronTrigger(
                day_of_week=settings.WEEKLY_REPORT_CRON_DAY,
                hour=settings.WEEKLY_REPORT_CRON_HOUR,
                minute=settings.WEEKLY_REPORT_CRON_MINUTE,
            ),
            id="weekly_ops_report_job",
            replace_existing=True,
        )
        scheduler.start()
        logger.info(
            "定时周报调度器已启动: 每周 %s %02d:%02d 自动生成周报",
            settings.WEEKLY_REPORT_CRON_DAY,
            settings.WEEKLY_REPORT_CRON_HOUR,
            settings.WEEKLY_REPORT_CRON_MINUTE,
        )

    yield

    if scheduler and scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="运营数据分析与自动周报平台 API",
    description=(
        "支持业务 CSV 上传与清洗审计、统一口径指标计算（GMV/订单数/客单价/转化率/留存率）、"
        "同比环比与阈值异常检测、定时可追溯 Markdown/PDF 周报生成推送，以及 JWT 角色权限隔离。"
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(data_router)
app.include_router(analytics_router)
app.include_router(reports_router)


@app.get("/health", tags=["0. 健康检查 (Health)"])
def health_check():
    """容器探针与服务存活状态检查."""
    return {"status": "ok", "service": get_settings().APP_NAME, "version": "1.0.0"}
