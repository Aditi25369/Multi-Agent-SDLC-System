"""
core/rbac.py — Role-Based Access Control

Defines what each role can do.
Used by API routes to enforce permissions.
"""

from enum import Enum
from typing import Dict, Set
from db.models import UserRole


class Permission(str, Enum):
    # Runs
    RUN_CREATE  = "run:create"
    RUN_READ    = "run:read"
    RUN_DELETE  = "run:delete"
    RUN_LIST    = "run:list"

    # HITL
    PHASE_APPROVE = "phase:approve"
    PHASE_REJECT  = "phase:reject"

    # LLM
    LLM_OVERRIDE  = "llm:override"
    LLM_VIEW      = "llm:view"

    # Memory
    MEMORY_READ   = "memory:read"
    MEMORY_DELETE = "memory:delete"

    # Sandbox
    SANDBOX_RUN   = "sandbox:run"

    # Admin
    USER_MANAGE   = "user:manage"
    AUDIT_VIEW    = "audit:view"
    SYSTEM_CONFIG = "system:config"


# ── Role → permissions mapping ────────────────────────────────────────────────

ROLE_PERMISSIONS: Dict[UserRole, Set[Permission]] = {

    UserRole.VIEWER: {
        Permission.RUN_READ,
        Permission.RUN_LIST,
        Permission.LLM_VIEW,
        Permission.MEMORY_READ,
    },

    UserRole.OPERATOR: {
        Permission.RUN_CREATE,
        Permission.RUN_READ,
        Permission.RUN_LIST,
        Permission.RUN_DELETE,
        Permission.PHASE_APPROVE,
        Permission.PHASE_REJECT,
        Permission.LLM_OVERRIDE,
        Permission.LLM_VIEW,
        Permission.MEMORY_READ,
        Permission.MEMORY_DELETE,
        Permission.SANDBOX_RUN,
    },

    UserRole.ADMIN: {p for p in Permission},  # all permissions
}


def has_permission(role: UserRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())


def check_permission(role: UserRole, permission: Permission) -> None:
    """Raise ValueError if role lacks permission."""
    if not has_permission(role, permission):
        raise PermissionError(
            f"Role '{role.value}' lacks permission '{permission.value}'"
        )


def get_permissions(role: UserRole) -> Set[str]:
    return {p.value for p in ROLE_PERMISSIONS.get(role, set())}