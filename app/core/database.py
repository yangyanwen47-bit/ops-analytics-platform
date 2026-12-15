"""SQLAlchemy 数据库连接与会话管理（兼容 PostgreSQL 与本地 SQLite）."""
from collections.abc import Generator
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from app.core.config import get_settings

settings = get_settings()


def _build_engine(database_url: str):
    """构建数据库引擎，针对 SQLite 自动创建父目录并开启多线程检查豁免."""
    connect_args = {}
    if database_url.startswith("sqlite:///"):
        db_file = database_url.replace("sqlite:///", "", 1)
        if db_file and db_file != ":memory:":
            Path(db_file).parent.mkdir(parents=True, exist_ok=True)
        connect_args["check_same_thread"] = False
        return create_engine(database_url, connect_args=connect_args)

    # PostgreSQL 连接池配置
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )


engine = _build_engine(settings.DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """ORM 模型基类."""


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖注入：数据库会话生命周期管理."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
