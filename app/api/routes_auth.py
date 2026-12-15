"""认证与用户信息路由."""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import create_access_token, get_current_user, verify_password
from app.models.entities import UserAccount
from app.schemas.dto import TokenResponse, UserInfoResponse

router = APIRouter(prefix="/api/v1/auth", tags=["1. 权限与认证 (Auth & RBAC)"])


@router.post("/login", response_model=TokenResponse, summary="账号登录签发 JWT")
def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[Session, Depends(get_db)],
):
    """验证用户名密码并签发包含角色 (`admin` / `analyst`) 的 JWT 访问令牌."""
    user = (
        db.query(UserAccount)
        .filter(UserAccount.username == form_data.username, UserAccount.is_active.is_(True))
        .first()
    )
    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(username=user.username, role=user.role)
    return TokenResponse(
        access_token=token,
        username=user.username,
        role=user.role,
    )


@router.get("/me", response_model=UserInfoResponse, summary="获取当前登录用户角色信息")
def read_current_user(current_user: Annotated[UserAccount, Depends(get_current_user)]):
    """返回当前 JWT 对应的账户及角色权限."""
    return UserInfoResponse(
        username=current_user.username,
        role=current_user.role,
        is_active=current_user.is_active,
    )
