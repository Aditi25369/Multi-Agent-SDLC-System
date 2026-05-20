"""
api/auth_routes.py — Authentication & User Management Endpoints

POST /auth/register     ← create account
POST /auth/login        ← get JWT tokens
POST /auth/refresh      ← refresh access token
GET  /auth/me           ← current user profile
PUT  /auth/me           ← update profile
GET  /admin/users       ← list users (admin only)
PUT  /admin/users/{id}  ← update user role (admin only)
DELETE /admin/users/{id}← delete user (admin only)
GET  /admin/audit       ← view audit logs (admin only)
"""

import logging
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import (
    create_access_token, create_refresh_token,
    decode_token, get_current_user, hash_password,
    require_admin, require_operator, verify_password,
)
from core.audit_log import audit_logger
from core.rate_limiter import rate_limiter
from db.models import AuditAction, AuditLog, User, UserRole, get_db

logger = logging.getLogger(__name__)
auth_router = APIRouter()

# ── Schemas ───────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    email:    EmailStr
    username: str  = Field(..., min_length=3, max_length=50)
    password: str  = Field(..., min_length=8)

class LoginRequest(BaseModel):
    email:    EmailStr
    password: str

class RefreshRequest(BaseModel):
    refresh_token: str

class UpdateProfileRequest(BaseModel):
    username: Optional[str] = Field(None, min_length=3, max_length=50)
    password: Optional[str] = Field(None, min_length=8)

class UpdateUserRequest(BaseModel):
    role:      Optional[UserRole] = None
    is_active: Optional[bool]     = None

class TokenResponse(BaseModel):
    access_token:  str
    refresh_token: str
    token_type:    str = "bearer"
    user:          dict

class UserResponse(BaseModel):
    id:         str
    email:      str
    username:   str
    role:       str
    is_active:  bool
    created_at: Optional[str]

# ── Auth endpoints ────────────────────────────────────────────────────────────

@auth_router.post("/auth/register", response_model=TokenResponse, status_code=201)
async def register(
    body: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Create a new user account."""
    # Check email uniqueness
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    # Check username uniqueness
    existing_u = await db.execute(select(User).where(User.username == body.username))
    if existing_u.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Username already taken")

    # First user gets admin role automatically
    count_result = await db.execute(select(User))
    is_first_user = not count_result.scalars().first()

    user = User(
        email=body.email,
        username=body.username,
        hashed_password=hash_password(body.password),
        role=UserRole.ADMIN if is_first_user else UserRole.VIEWER,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    await db.commit()
    await db.refresh(user)

    await audit_logger.log(
        action=AuditAction.REGISTER,
        user_id=str(user.id),
        resource="user",
        resource_id=str(user.id),
        details={"email": body.email, "role": user.role.value},
        request=request,
    )

    return TokenResponse(
        access_token=create_access_token(str(user.id), user.role.value),
        refresh_token=create_refresh_token(str(user.id)),
        user=user.to_dict(),
    )


@auth_router.post("/auth/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Login and receive JWT tokens."""
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()

    if not user or not verify_password(body.password, user.hashed_password):
        await audit_logger.log(
            action=AuditAction.LOGIN,
            details={"email": body.email, "success": False},
            request=request,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")

    # Update last login
    user.last_login = datetime.now(timezone.utc)
    await db.commit()

    await audit_logger.log(
        action=AuditAction.LOGIN,
        user_id=str(user.id),
        resource="user",
        resource_id=str(user.id),
        details={"success": True},
        request=request,
    )

    return TokenResponse(
        access_token=create_access_token(str(user.id), user.role.value),
        refresh_token=create_refresh_token(str(user.id)),
        user=user.to_dict(),
    )


@auth_router.post("/auth/refresh", response_model=TokenResponse)
async def refresh_token(
    body: RefreshRequest,
    db: AsyncSession = Depends(get_db),
):
    """Get new access token using refresh token."""
    payload = decode_token(body.refresh_token)

    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid token type")

    user_id = payload.get("sub")
    result = await db.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one_or_none()

    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive")

    return TokenResponse(
        access_token=create_refresh_token(str(user.id)),
        refresh_token=create_refresh_token(str(user.id)),
        user=user.to_dict(),
    )


@auth_router.get("/auth/me")
async def get_me(current_user: User = Depends(get_current_user)):
    """Get current user profile."""
    from core.rbac import get_permissions
    data = current_user.to_dict()
    data["permissions"] = list(get_permissions(current_user.role))
    return data


@auth_router.put("/auth/me")
async def update_me(
    body: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update own profile."""
    if body.username:
        existing = await db.execute(
            select(User).where(User.username == body.username, User.id != current_user.id)
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Username already taken")
        current_user.username = body.username

    if body.password:
        current_user.hashed_password = hash_password(body.password)

    await db.commit()
    return current_user.to_dict()


# ── Admin endpoints ───────────────────────────────────────────────────────────

@auth_router.get("/admin/users", dependencies=[Depends(require_admin)])
async def list_users(
    db: AsyncSession = Depends(get_db),
    limit: int = 50,
    offset: int = 0,
):
    """List all users (admin only)."""
    result = await db.execute(select(User).limit(limit).offset(offset))
    users = result.scalars().all()
    return [u.to_dict() for u in users]


@auth_router.put("/admin/users/{user_id}", dependencies=[Depends(require_admin)])
async def update_user(
    user_id: str,
    body: UpdateUserRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update user role or active status (admin only)."""
    result = await db.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    changes = {}
    if body.role is not None:
        changes["role"] = body.role.value
        user.role = body.role
    if body.is_active is not None:
        changes["is_active"] = body.is_active
        user.is_active = body.is_active

    await db.commit()

    await audit_logger.log(
        action=AuditAction.USER_UPDATE,
        user_id=str(current_user.id),
        resource="user",
        resource_id=user_id,
        details=changes,
        request=request,
    )
    return user.to_dict()


@auth_router.delete("/admin/users/{user_id}", dependencies=[Depends(require_admin)])
async def delete_user(
    user_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a user (admin only). Cannot delete yourself."""
    if user_id == str(current_user.id):
        raise HTTPException(status_code=400, detail="Cannot delete your own account")

    result = await db.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    await db.delete(user)
    await db.commit()

    await audit_logger.log(
        action=AuditAction.USER_DELETE,
        user_id=str(current_user.id),
        resource="user",
        resource_id=user_id,
        request=request,
    )
    return {"status": "deleted"}


@auth_router.get("/admin/audit", dependencies=[Depends(require_admin)])
async def get_audit_logs(
    db: AsyncSession = Depends(get_db),
    user_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    """View audit logs (admin only)."""
    logs = await audit_logger.get_logs(db, user_id=user_id, limit=limit, offset=offset)
    return [log.to_dict() for log in logs]