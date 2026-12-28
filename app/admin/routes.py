"""Assemble the admin console without coupling its business modules."""

from fastapi import APIRouter, Depends

from app.admin import admins, auth, credentials, datasources, reports, settings, tokens
from app.security.admin_rbac import require_admin_access

router = APIRouter()
_rbac = [Depends(require_admin_access)]
for module in (auth, datasources, tokens, credentials, reports, settings, admins):
    router.include_router(module.router, prefix="/admin", dependencies=_rbac)
