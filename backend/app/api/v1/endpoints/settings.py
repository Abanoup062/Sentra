from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
from ....core.config import settings
from ....core import runtime_settings
from ....core.auth import require_admin, AuthenticatedUser

router = APIRouter()

class SettingsUpdateRequest(BaseModel):
    block_threshold: Optional[float] = Field(None, ge=0.0, le=1.0)
    sanitize_threshold: Optional[float] = Field(None, ge=0.0, le=1.0)
    cache_threshold: Optional[float] = Field(None, ge=0.0, le=1.0)
    timeout_sla_ms: Optional[int] = Field(None, ge=100)
    preset: Optional[str] = Field(None, description="relaxed | balanced | strict")
    pii_action: Optional[str] = Field(None, description="sanitize | block | flag")
    pii_enabled: Optional[bool] = None
    injection_enabled: Optional[bool] = None
    jailbreak_enabled: Optional[bool] = None
    rate_limit_per_minute: Optional[int] = Field(None, ge=1)

@router.get("")
async def get_system_settings():
    """Return active runtime configurations and security thresholds."""
    return {
        "block_threshold": settings.PROMPT_INJECTION_BLOCK_THRESHOLD,
        "sanitize_threshold": settings.PROMPT_INJECTION_SANITIZE_THRESHOLD,
        "cache_threshold": settings.SEMANTIC_CACHE_SIMILARITY_THRESHOLD,
        "pii_action": settings.PII_ACTION,
        "categories": settings.enabled_categories,
        "rate_limit_per_minute": settings.RATE_LIMIT_PER_MINUTE,
        "presets": list(runtime_settings.PRESETS),
        "environment": settings.ENVIRONMENT,
        "debug": settings.DEBUG,
        "api_v1_str": settings.API_V1_STR,
    }

@router.post("")
async def update_system_settings(
    req: SettingsUpdateRequest,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Update runtime configurations dynamically without server reboot."""
    updates = {}
    if req.preset:
        if req.preset.lower() not in runtime_settings.PRESETS:
            raise HTTPException(status_code=400, detail="preset must be relaxed, balanced or strict")
        updates.update(runtime_settings.PRESETS[req.preset.lower()])
    if req.block_threshold is not None:
        updates["PROMPT_INJECTION_BLOCK_THRESHOLD"] = req.block_threshold
    if req.sanitize_threshold is not None:
        updates["PROMPT_INJECTION_SANITIZE_THRESHOLD"] = req.sanitize_threshold
    if req.cache_threshold is not None:
        updates["SEMANTIC_CACHE_SIMILARITY_THRESHOLD"] = req.cache_threshold
    if req.pii_action:
        if req.pii_action.lower() not in ("sanitize", "block", "flag"):
            raise HTTPException(status_code=400, detail="pii_action must be sanitize, block or flag")
        updates["PII_ACTION"] = req.pii_action.lower()
    for name, key in (("pii_enabled", "PII_ENABLED"), ("injection_enabled", "INJECTION_ENABLED"),
                      ("jailbreak_enabled", "JAILBREAK_ENABLED"), ("rate_limit_per_minute", "RATE_LIMIT_PER_MINUTE")):
        val = getattr(req, name)
        if val is not None:
            updates[key] = val
    block = updates.get("PROMPT_INJECTION_BLOCK_THRESHOLD", settings.PROMPT_INJECTION_BLOCK_THRESHOLD)
    san = updates.get("PROMPT_INJECTION_SANITIZE_THRESHOLD", settings.PROMPT_INJECTION_SANITIZE_THRESHOLD)
    if san > block:
        raise HTTPException(status_code=400, detail="sanitize_threshold must not exceed block_threshold")
    return {"status": "updated", "settings": runtime_settings.apply(updates)}
