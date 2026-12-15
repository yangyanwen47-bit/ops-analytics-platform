"""数据接入、CSV 上传与清洗审计日志路由."""
import io
import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
import pandas as pd
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user, require_admin
from app.models.entities import CleaningLog, OperationEvent, UserAccount
from app.schemas.dto import CleaningLogOut
from app.services.cleaning import DataCleaningError
from app.services.repository import ingest_dataframe

router = APIRouter(prefix="/api/v1/data", tags=["2. 数据接入与清洗 (Ingestion & Cleaning)"])


@router.post("/upload-csv", summary="上传业务 CSV 并自动执行数据清洗（仅管理员）")
async def upload_operations_csv(
    file: Annotated[UploadFile, File(description="业务行为与订单明细 CSV 文件")],
    replace_existing: Annotated[bool, Form(description="是否清空历史数据后全量替换")] = False,
    is_synthetic: Annotated[bool, Form(description="是否标记为模拟测试数据")] = False,
    admin_user: Annotated[UserAccount, Depends(require_admin)] = None,
    db: Annotated[Session, Depends(get_db)] = None,
):
    """接收上传的 CSV 文件，完成缺失值、重复值与异常值清洗，记录清洗日志并自动刷新异常检测."""
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="仅支持上传 .csv 格式文件",
        )

    raw_bytes = await file.read()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw_bytes.decode("gbk")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="CSV 文件编码无法识别，请使用 UTF-8 或 GBK 编码",
            ) from exc

    try:
        raw_df = pd.read_csv(io.StringIO(text))
        audit = ingest_dataframe(
            db=db,
            raw_df=raw_df,
            source_filename=file.filename,
            operator=admin_user.username,
            is_synthetic=is_synthetic,
            replace_existing=replace_existing,
        )
    except DataCleaningError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"CSV 解析或入库失败: {exc}") from exc

    return {"message": "数据接入与清洗完成", "audit": audit.to_dict()}


@router.post("/reload-sample", summary="一键重置并加载内置模拟订单数据（仅管理员）")
def reload_builtin_sample(
    admin_user: Annotated[UserAccount, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
):
    """重新载入内置的模拟业务数据集，用于演示清洗审计日志与异常检测效果."""
    sample_path = Path(get_settings().SAMPLE_DATA_PATH)
    if not sample_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到内置模拟数据文件")

    raw_df = pd.read_csv(sample_path)
    audit = ingest_dataframe(
        db=db,
        raw_df=raw_df,
        source_filename=f"[内置模拟数据] {sample_path.name}",
        operator=admin_user.username,
        is_synthetic=True,
        replace_existing=True,
    )
    return {"message": "内置模拟数据集已重置并完成清洗", "audit": audit.to_dict()}


@router.get("/cleaning-logs", response_model=list[CleaningLogOut], summary="查询历史清洗审计日志")
def list_cleaning_logs(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    """管理员与分析师均可查看每次数据接入的清洗明细与剔除原因."""
    logs = db.query(CleaningLog).order_by(CleaningLog.id.desc()).limit(50).all()
    return [
        CleaningLogOut(
            batch_id=item.batch_id,
            source_filename=item.source_filename,
            is_synthetic=item.is_synthetic,
            raw_rows=item.raw_rows,
            valid_rows=item.valid_rows,
            missing_dropped=item.missing_dropped,
            missing_filled=item.missing_filled,
            duplicates_removed=item.duplicates_removed,
            outliers_removed=item.outliers_removed,
            rules_detail=json.loads(item.rules_detail_json),
            operator=item.operator,
            created_at=item.created_at,
        )
        for item in logs
    ]


@router.get("/metadata", summary="获取当前数据集可用日期范围与渠道列表")
def get_dataset_metadata(
    _: Annotated[UserAccount, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    """供前端看板初始化日期选择器与渠道筛选器."""
    min_d, max_d, total_rows = db.query(
        func.min(OperationEvent.event_date),
        func.max(OperationEvent.event_date),
        func.count(OperationEvent.id),
    ).one()
    channels = [
        r[0]
        for r in db.query(OperationEvent.channel).distinct().order_by(OperationEvent.channel).all()
        if r[0]
    ]
    has_synthetic = (
        db.query(OperationEvent.id).filter(OperationEvent.is_synthetic.is_(True)).first() is not None
    )
    return {
        "total_valid_events": int(total_rows or 0),
        "min_date": min_d.isoformat() if min_d else None,
        "max_date": max_d.isoformat() if max_d else None,
        "channels": channels,
        "has_synthetic_data": has_synthetic,
    }
