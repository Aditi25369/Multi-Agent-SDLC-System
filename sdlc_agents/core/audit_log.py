"""
core/audit_log.py — Immutable Audit Trail

Records every significant user action:
- who did it
- what they did
- when
- from where (IP)
- on what resource
"""

import logging
from typing import Any, Dict, Optional

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import AuditAction, AuditLog, AsyncSessionLocal

logger = logging.getLogger(__name__)


class AuditLogger:
    """Records user actions to the audit_logs table."""

    @staticmethod
    async def log(
        action:      AuditAction,
        user_id:     Optional[str]  = None,
        resource:    Optional[str]  = None,
        resource_id: Optional[str]  = None,
        details:     Optional[Dict[str, Any]] = None,
        request:     Optional[Request] = None,
    ) -> None:
        """
        Write an audit log entry.
        Uses its own DB session so it never fails the main request.
        """
        ip_address = None
        user_agent = None

        if request:
            # Get real IP (handles proxies)
            forwarded = request.headers.get("X-Forwarded-For")
            ip_address = forwarded.split(",")[0].strip() if forwarded else (
                request.client.host if request.client else None
            )
            user_agent = request.headers.get("User-Agent", "")[:500]

        try:
            async with AsyncSessionLocal() as session:
                log_entry = AuditLog(
                    user_id=user_id,
                    action=action,
                    resource=resource,
                    resource_id=resource_id,
                    details=details or {},
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
                session.add(log_entry)
                await session.commit()
                logger.debug(
                    f"📋 Audit: {action.value} | "
                    f"user={user_id} | "
                    f"resource={resource}/{resource_id}"
                )
        except Exception as e:
            # Never let audit logging break the main flow
            logger.error(f"Audit log write failed: {e}", exc_info=True)

    @staticmethod
    async def get_logs(
        db: AsyncSession,
        user_id:  Optional[str] = None,
        action:   Optional[AuditAction] = None,
        limit:    int = 100,
        offset:   int = 0,
    ):
        """Query audit logs with optional filters."""
        from sqlalchemy import select, desc
        stmt = select(AuditLog).order_by(desc(AuditLog.created_at))

        if user_id:
            from uuid import UUID
            stmt = stmt.where(AuditLog.user_id == UUID(user_id))
        if action:
            stmt = stmt.where(AuditLog.action == action)

        stmt = stmt.limit(limit).offset(offset)
        result = await db.execute(stmt)
        return result.scalars().all()


# Shared instance
audit_logger = AuditLogger()