"""Assemble the admin console without coupling its business modules."""

from fastapi import APIRouter

from app.admin import auth, credentials, datasources, reports, settings, tokens

router = APIRouter()
for module in (auth, datasources, tokens, credentials, reports, settings):
    router.include_router(module.router, prefix="/admin")
