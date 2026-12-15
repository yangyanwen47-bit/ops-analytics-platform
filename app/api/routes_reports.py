"""可追溯自动周报生成、历史归档查询与文件下载路由."""
import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, require_admin
from app.models.entities import UserAccount, WeeklyReport
from app.schemas.dto import GenerateReportRequest, WeeklyReportOut
from app.services.repository import generate_and_persist_weekly_report

router = APIRouter(prefix="/api/v1/reports", tags=["4. 自动周报与消息推送 (Automated Weekly Reports)"])


@router.post("/generate", response_model=WeeklyReportOut, summary="手动生成并推送可追溯周报（仅管理员）")
def trigger_weekly_report(
    req: GenerateReportRequest,
    admin_user: Annotated[UserAccount, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
):
    """管理员触发指定统计窗口的 Markdown & PDF 周报生成，并可同步推送至 Webhook 或邮件."""
    entity = generate_and_persist_weekly_report(
        db=db,
        period_end=req.period_end,
        generated_by=admin_user.username,
        push_webhook=req.push_webhook,
        push_email=req.push_email,
        webhook_url_override=req.webhook_url_override,
    )
    return WeeklyReportOut(
        report_code=entity.report_code,
        period_start=entity.period_start,
        period_end=entity.period_end,
        metric_version=entity.metric_version,
        data_snapshot_hash=entity.data_snapshot_hash,
        summary=json.loads(entity.summary_json),
        markdown_path=entity.markdown_path,
        pdf_path=entity.pdf_path,
        notify_status=entity.notify_status,
        generated_by=entity.generated_by,
        created_at=entity.created_at,
    )


@router.get("", response_model=list[WeeklyReportOut], summary="查询历史周报归档列表")
def list_weekly_reports(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    rows = db.query(WeeklyReport).order_by(WeeklyReport.id.desc()).limit(30).all()
    return [
        WeeklyReportOut(
            report_code=r.report_code,
            period_start=r.period_start,
            period_end=r.period_end,
            metric_version=r.metric_version,
            data_snapshot_hash=r.data_snapshot_hash,
            summary=json.loads(r.summary_json),
            markdown_path=r.markdown_path,
            pdf_path=r.pdf_path,
            notify_status=r.notify_status,
            generated_by=r.generated_by,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/{report_code}", summary="获取单份周报全文及溯源元数据")
def get_weekly_report_detail(
    report_code: str,
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    r = db.query(WeeklyReport).filter(WeeklyReport.report_code == report_code).first()
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="周报不存在")
    return {
        "report_code": r.report_code,
        "period_start": r.period_start.isoformat(),
        "period_end": r.period_end.isoformat(),
        "metric_version": r.metric_version,
        "data_snapshot_hash": r.data_snapshot_hash,
        "summary": json.loads(r.summary_json),
        "markdown_content": r.markdown_content,
        "notify_status": r.notify_status,
        "generated_by": r.generated_by,
        "created_at": r.created_at.isoformat(),
    }


@router.get("/{report_code}/download/{fmt}", summary="下载 Markdown 或 PDF 格式周报文件")
def download_report_file(
    report_code: str,
    fmt: str,
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    r = db.query(WeeklyReport).filter(WeeklyReport.report_code == report_code).first()
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="周报不存在")

    fmt_lower = fmt.lower()
    if fmt_lower == "md":
        target = Path(r.markdown_path)
        media_type = "text/markdown; charset=utf-8"
    elif fmt_lower == "pdf":
        target = Path(r.pdf_path)
        media_type = "application/pdf"
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅支持下载 md 或 pdf 格式")

    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="周报物理文件不存在，请重新生成")

    return FileResponse(path=str(target), media_type=media_type, filename=target.name)
