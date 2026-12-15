"""全局配置管理模块."""
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """系统环境变量配置项."""

    APP_NAME: str = "运营数据分析与自动周报平台"
    APP_ENV: str = "development"
    DATABASE_URL: str = f"sqlite:///{(BASE_DIR / 'data' / 'ops_analytics.db').as_posix()}"

    # JWT 鉴权配置
    JWT_SECRET_KEY: str = "ops-pulse-jwt-secret-key-please-override-in-prod-2026"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 720

    # 预置账号配置
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str = "admin123"
    ANALYST_USERNAME: str = "analyst"
    ANALYST_PASSWORD: str = "analyst123"

    # 异常检测阈值配置
    ANOMALY_DOD_DROP_THRESHOLD: float = -0.25      # 日环比下跌超过 25% 告警
    ANOMALY_WOW_DROP_THRESHOLD: float = -0.20      # 周同比下跌超过 20% 告警
    ANOMALY_MIN_CONVERSION_RATE: float = 0.03      # 整体支付转化率低于 3.0% 告警
    ANOMALY_ZSCORE_THRESHOLD: float = 2.2          # 滑动窗口 Z-Score 绝对值阈值

    # 周报调度与推送配置
    ENABLE_SCHEDULER: bool = True
    WEEKLY_REPORT_CRON_DAY: str = "mon"
    WEEKLY_REPORT_CRON_HOUR: int = 8
    WEEKLY_REPORT_CRON_MINUTE: int = 30
    REPORTS_DIR: str = str(BASE_DIR / "reports_output")
    SAMPLE_DATA_PATH: str = str(BASE_DIR / "data" / "sample_operations_data.csv")

    WEBHOOK_URL: str = ""
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_TO_EMAILS: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """获取单例配置对象."""
    return Settings()
