"""FastAPI 接口集成测试：验证 JWT 登录、管理员/分析师读写权限隔离及自动周报生成."""
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import config
from app.core.database import Base, get_db
from app.main import app
from app.services.repository import ensure_default_users


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """使用临时 SQLite 数据库与临时周报输出目录构建隔离测试客户端."""
    test_db_path = tmp_path / "test_ops.db"
    reports_dir = tmp_path / "reports_out"
    monkeypatch.setenv("ENABLE_SCHEDULER", "false")
    monkeypatch.setenv("REPORTS_DIR", str(reports_dir))
    config.get_settings.cache_clear()

    test_engine = create_engine(
        f"sqlite:///{test_db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    db = TestingSessionLocal()
    ensure_default_users(db)
    db.close()

    def _override_get_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    config.get_settings.cache_clear()


def _login_token(client: TestClient, username: str, password: str) -> str:
    resp = client.post(
        "/api/v1/auth/login",
        data={"username": username, "password": password},
    )
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_rbac_analyst_readonly_and_admin_full_workflow(client: TestClient):
    admin_token = _login_token(client, "admin", "admin123")
    analyst_token = _login_token(client, "analyst", "analyst123")

    csv_content = (
        "event_id,event_time,user_id,channel,event_type,product_id,product_name,category,order_id,quantity,order_amount\n"
        "E101,2026-12-10 10:00:00,U1,抖音直播,visit,,,,,,0\n"
        "E102,2026-12-10 10:03:00,U1,抖音直播,pay,SKU-1,降噪耳机,影音,ORD-901,1,399.0\n"
    ).encode("utf-8")

    # 1. 分析师尝试上传 CSV -> 必须返回 403 Forbidden
    forbidden_upload = client.post(
        "/api/v1/data/upload-csv",
        files={"file": ("demo.csv", csv_content, "text/csv")},
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert forbidden_upload.status_code == 403

    # 2. 管理员上传 CSV -> 200 成功清洗入库
    ok_upload = client.post(
        "/api/v1/data/upload-csv",
        files={"file": ("demo.csv", csv_content, "text/csv")},
        data={"replace_existing": "true", "is_synthetic": "true"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert ok_upload.status_code == 200
    assert ok_upload.json()["audit"]["valid_rows"] == 2

    # 3. 分析师只读查询 KPI 与清洗日志 -> 200 正常读取
    kpi_resp = client.get(
        "/api/v1/analytics/kpi",
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert kpi_resp.status_code == 200
    assert kpi_resp.json()["gmv"] == 399.0

    # 4. 分析师尝试手动触发周报生成 -> 403 Forbidden
    forbidden_rep = client.post(
        "/api/v1/reports/generate",
        json={"push_webhook": True},
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert forbidden_rep.status_code == 403

    # 5. 管理员生成可追溯周报并校验 Markdown & PDF 物理文件存在
    rep_resp = client.post(
        "/api/v1/reports/generate",
        json={"push_webhook": True, "push_email": False},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert rep_resp.status_code == 200
    rep_data = rep_resp.json()
    assert len(rep_data["data_snapshot_hash"]) == 16
    assert Path(rep_data["markdown_path"]).exists()
    assert Path(rep_data["pdf_path"]).exists()

    # 6. 分析师可下载生成的 PDF 周报
    dl_pdf = client.get(
        f"/api/v1/reports/{rep_data['report_code']}/download/pdf",
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert dl_pdf.status_code == 200
    assert dl_pdf.headers["content-type"] == "application/pdf"
