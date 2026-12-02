import uuid
import time
import hashlib
from typing import Optional, List
from fastapi import APIRouter, HTTPException, status, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ....models.schemas import ChatRequest, ChatResponse, TokenUsage, SecurityCheckResult, PIIResult
from ....security.detector import detector
from ....security.pii import scan_pii
from ....security.geo import geolocate
from ....optimization.ratelimit import rate_limiter
from ....core.config import settings
from ....gateway.analyzer import analyzer
from ....routing.engine import router
from ....optimization.cache import semantic_cache
from ....providers.base import llm_service
from ....database.session import get_db
from ....database import crud
from ....core.auth import get_optional_user, AuthenticatedUser

api_router = APIRouter()

@api_router.post("/chat", response_model=ChatResponse)
async def gateway_chat(
    req: ChatRequest,
    raw_request: Request = None,
    response: Response = None,
    current_user: Optional[AuthenticatedUser] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Primary Sentra Gateway lifecycle endpoint.
    1. Analyzes prompt characteristics
    2. Runs prompt injection & cybersecurity scan
    3. Blocks malicious queries (HTTP 403) and logs security incident
    4. Performs semantic vector cache lookup
    5. Routes to optimal LLM provider
    6. Returns execution telemetry, completion, and persists audit logs
    """
    req_id = f"req_{uuid.uuid4().hex[:8]}"
    start_time = time.perf_counter()
    client_ip = "127.0.0.1"
    if raw_request and raw_request.client:
        client_ip = raw_request.client.host

    tenant = str(current_user.id) if current_user else "anon"

    # Step -1: Rate limiting (per API key / user / IP). Returns 429 + Retry-After.
    if settings.RATE_LIMIT_ENABLED:
        rl_key = None
        if raw_request is not None:
            rl_key = raw_request.headers.get("x-api-key") or raw_request.headers.get("authorization")
        rl_key = hashlib.sha256((rl_key or "").encode()).hexdigest()[:16] if rl_key else (tenant if current_user else client_ip)
        allowed, remaining, retry_after = await rate_limiter.check(rl_key)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"error": "RATE_LIMIT_EXCEEDED", "retry_after_seconds": retry_after,
                        "message": "Too many requests. Slow down and retry later."},
                headers={"Retry-After": str(retry_after)},
            )

    provider_ms = 0.0

    def _set_overhead():
        # Gateway overhead = everything except the upstream model call (analysis, security, PII, cache, routing).
        if response is not None:
            total = (time.perf_counter() - start_time) * 1000
            response.headers["X-Gateway-Overhead-Ms"] = f"{max(0.0, total - provider_ms):.2f}"

    # Step 0: PII detection. Logs and incident snippets only ever see the masked prompt.
    pii_scan = scan_pii(req.prompt) if settings.PII_ENABLED else scan_pii('')
    pii_action = (settings.PII_ACTION or "sanitize").lower()
    if pii_action not in ("sanitize", "block", "flag"):
        pii_action = "sanitize"
    masked_prompt = pii_scan.sanitized_prompt
    pii_result = PIIResult(
        detected=pii_scan.has_pii,
        types=pii_scan.types,
        counts=pii_scan.counts,
        action=pii_action.upper() if pii_scan.has_pii else "ALLOW",
    )

    # Step 1: Request Analyzer
    analysis = analyzer.analyze(masked_prompt)

    # Step 2: Prompt Injection Detection
    sec_result = await detector.scan(req.prompt)

    if not sec_result.is_safe and sec_result.action == "SANITIZE":
        # Real sanitize: neutralize the dangerous part, log the incident, then forward the cleaned prompt.
        await crud.create_security_incident(
            db=db,
            attack_type=sec_result.attack_type or "Potential Adversarial Prompt",
            risk_score=sec_result.risk_score,
            matched_rule="RULE_PROMPT_SANITIZED",
            client_ip=client_ip,
            malicious_snippet=masked_prompt[:250],
            action_taken="sanitize",
            incident_id=f"sec_{uuid.uuid4().hex[:8]}",
        )
        cleaned = sec_result.sanitized_prompt or req.prompt
        req.prompt = scan_pii(cleaned).sanitized_prompt if pii_scan.has_pii and pii_action == "sanitize" else cleaned
        masked_prompt = scan_pii(cleaned).sanitized_prompt

    elif not sec_result.is_safe:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000 + sec_result.latency_ms, 2)
        attack_type = sec_result.attack_type or "Prompt Injection Detected"
        action = sec_result.action or "BLOCK"

        # Persist threat incident to security_incidents table
        await crud.create_security_incident(
            db=db,
            attack_type=attack_type,
            risk_score=sec_result.risk_score,
            matched_rule="RULE_PROMPT_INJECTION_DEFENSE",
            client_ip=client_ip,
            malicious_snippet=masked_prompt[:250],
            action_taken=action,
            incident_id=f"sec_{uuid.uuid4().hex[:8]}",
        )

        # Persist blocked audit record to request_logs table
        prompt_tokens = max(1, len(req.prompt.split()) * 4 // 3)
        await crud.create_request_log(
            db=db,
            prompt_snippet=masked_prompt[:150],
            task_type=analysis.task_type if analysis else "Security Threat",
            selected_model="N/A (Shield Block)",
            provider="security_shield",
            status="BLOCKED",
            latency_ms=elapsed_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=0,
            total_tokens=prompt_tokens,
            cost_usd=0.0,
            cache_hit=False,
            risk_score=sec_result.risk_score,
            action_taken=action,
            log_id=req_id,
            user_id=current_user.id if current_user else None,
        )

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "PROMPT_INJECTION_DETECTED",
                "risk_score": sec_result.risk_score,
                "attack_type": attack_type,
                "action": action,
                "message": "Request intercepted and blocked by Sentra AI Security Shield.",
                "latency_ms": elapsed_ms,
            },
        )

    # Step 2b: PII policy (after injection scan so attacks are still reported as attacks)
    if pii_scan.has_pii:
        pii_label = ", ".join(pii_scan.types)
        await crud.create_security_incident(
            db=db,
            attack_type=f"PII Leak ({pii_label})"[:64],
            risk_score=0.75,
            matched_rule="RULE_PII_DETECTION",
            client_ip=client_ip,
            malicious_snippet=masked_prompt[:250],
            action_taken="block" if pii_action == "block" else ("flag" if pii_action == "flag" else "sanitize"),
            incident_id=f"sec_{uuid.uuid4().hex[:8]}",
        )
        if pii_action == "block":
            await crud.create_request_log(
                db=db,
                prompt_snippet=masked_prompt[:150],
                task_type="PII Policy Block",
                selected_model="N/A (PII Block)",
                provider="security_shield",
                status="BLOCKED",
                latency_ms=pii_scan.latency_ms,
                prompt_tokens=analysis.estimated_prompt_tokens,
                completion_tokens=0,
                total_tokens=analysis.estimated_prompt_tokens,
                cost_usd=0.0,
                cache_hit=False,
                risk_score=0.75,
                action_taken="BLOCK",
                log_id=req_id,
                user_id=current_user.id if current_user else None,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "PII_DETECTED",
                    "pii_types": pii_scan.types,
                    "action": "BLOCK",
                    "message": "Request contains personal data and was blocked by Sentra PII policy.",
                },
            )
        if pii_action == "sanitize":
            # Everything downstream (cache, router, LLM provider) only sees the masked prompt.
            req.prompt = masked_prompt

    # Step 3: Semantic Cache Lookup
    cached_entry = await semantic_cache.lookup(req.prompt, tenant)
    if cached_entry:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
        tokens_obj = TokenUsage(**cached_entry["tokens"])
        cost_usd = 0.00001

        # Persist cached request to audit logs
        await crud.create_request_log(
            db=db,
            prompt_snippet=masked_prompt[:150],
            task_type=analysis.task_type,
            selected_model=f"{cached_entry['model']} (Cached)",
            provider="semantic_cache",
            status="CACHED",
            latency_ms=elapsed_ms,
            prompt_tokens=tokens_obj.prompt_tokens,
            completion_tokens=tokens_obj.completion_tokens,
            total_tokens=tokens_obj.total_tokens,
            cost_usd=cost_usd,
            cache_hit=True,
            risk_score=sec_result.risk_score,
            action_taken=sec_result.action,
            log_id=req_id,
            user_id=current_user.id if current_user else None,
        )

        _set_overhead()
        return ChatResponse(
            request_id=req_id,
            response_text=cached_entry["response"],
            model_used=f"{cached_entry['model']} (Cached)",
            provider="semantic_cache",
            latency_ms=elapsed_ms,
            tokens=tokens_obj,
            cost_usd=cost_usd,
            cached=True,
            security=sec_result,
            analysis=analysis,
        )

    # Step 4: Model Router (honoring user's per-profile provider priority if set)
    preferred_model = req.preferred_model
    if not preferred_model and current_user:
        try:
            from sqlalchemy import text
            pref_res = await db.execute(
                text("SELECT provider_priorities FROM public.user_profiles WHERE id::text = :uid LIMIT 1;"),
                {"uid": str(current_user.id)},
            )
            pref_row = pref_res.fetchone()
            if pref_row and isinstance(pref_row[0], dict) and pref_row[0]:
                top_provider = min(pref_row[0].items(), key=lambda kv: int(kv[1]))[0]
                provider_default_models = {
                    "openai": "gpt-4o-mini",
                    "gemini": "gemini-3.5-flash-lite",
                    "anthropic": "claude-3-5-sonnet",
                    "ollama": "llama3-8b-local",
                }
                db_default_model = None
                try:
                    m_res = await db.execute(
                        text("SELECT default_model FROM public.llm_providers WHERE name = :n LIMIT 1;"),
                        {"n": top_provider.lower()},
                    )
                    m_row = m_res.fetchone()
                    if m_row and m_row[0]:
                        db_default_model = m_row[0]
                except Exception:
                    pass
                preferred_model = db_default_model or provider_default_models.get(top_provider)
        except Exception:
            pass

    provider, model, fallback_chain = router.route(
        analysis=analysis,
        strategy=req.routing_strategy,
        preferred_model=preferred_model,
    )

    # If the routed provider has no key configured, walk the fallback chain to the
    # first provider that does, instead of silently serving simulated output.
    if not await llm_service.provider_available(provider):
        for fb_model in fallback_chain:
            fb_provider = router._resolve_provider(fb_model)
            if await llm_service.provider_available(fb_provider):
                provider, model = fb_provider, fb_model
                break

    # Step 5: Provider Execution
    completion, tokens_dict, latency = await llm_service.execute(
        prompt=req.prompt,
        provider=provider,
        model=model,
        temperature=req.temperature,
        max_tokens=req.max_tokens,
    )

    provider_ms = float(latency)

    # Step 5b: Output scan. Mask PII / secrets the model may have leaked before returning or caching.
    if settings.PII_ENABLED:
        out_scan = scan_pii(completion)
        if out_scan.has_pii:
            completion = out_scan.sanitized_prompt
            await crud.create_security_incident(
                db=db,
                attack_type=f"PII in Model Output ({', '.join(out_scan.types)})"[:64],
                risk_score=0.7,
                matched_rule="RULE_OUTPUT_PII",
                client_ip=client_ip,
                malicious_snippet=completion[:250],
                action_taken="sanitize",
                incident_id=f"sec_{uuid.uuid4().hex[:8]}",
            )

    # Step 6: Store in cache (scoped to the tenant). Never cache simulated
    # fallback output: a placeholder answer must never be served later as if a
    # real model produced it.
    if not completion.startswith("[SIMULATED RESPONSE"):
        await semantic_cache.store(req.prompt, completion, model, tokens_dict, tenant)

    # Step 7: Cost Calculation
    cost_per_1k = 0.0 if provider == "ollama" else router.MODEL_COSTS.get(model, 0.002)
    cost_usd = round((tokens_dict["total_tokens"] / 1000.0) * cost_per_1k, 6)

    # Persist successful request to database
    await crud.create_request_log(
        db=db,
        prompt_snippet=masked_prompt[:150],
        task_type=analysis.task_type,
        selected_model=model,
        provider=provider,
        status="SUCCESS",
        latency_ms=latency,
        prompt_tokens=tokens_dict["prompt_tokens"],
        completion_tokens=tokens_dict["completion_tokens"],
        total_tokens=tokens_dict["total_tokens"],
        cost_usd=cost_usd,
        cache_hit=False,
        risk_score=sec_result.risk_score,
        action_taken=sec_result.action,
        log_id=req_id,
        user_id=current_user.id if current_user else None,
    )

    _set_overhead()
    return ChatResponse(
        request_id=req_id,
        response_text=completion,
        model_used=model,
        provider=provider,
        latency_ms=latency,
        tokens=TokenUsage(**tokens_dict),
        cost_usd=cost_usd,
        cached=False,
        security=sec_result,
        analysis=analysis,
        pii=pii_result,
    )

@api_router.post("/security/scan", response_model=SecurityCheckResult)
async def scan_prompt(prompt: str):
    """
    Dedicated endpoint to evaluate prompt injection risk without calling LLMs.
    """
    return await detector.scan(prompt)

@api_router.post("/security/pii/scan")
async def scan_prompt_pii(prompt: str):
    """
    Detect PII in a prompt without calling LLMs. Returns types, counts and the masked prompt.
    """
    r = scan_pii(prompt)
    return {
        "detected": r.has_pii,
        "types": r.types,
        "counts": r.counts,
        "matches": [m.to_dict() for m in r.matches],
        "sanitized_prompt": r.sanitized_prompt,
        "latency_ms": r.latency_ms,
    }

@api_router.get("/requests")
async def get_requests(
    skip: int = 0,
    limit: int = 50,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieve paginated audit logs for gateway requests.
    """
    return await crud.get_request_logs(db=db, skip=skip, limit=limit, status_filter=status)

@api_router.get("/security/incidents")
async def get_security_incidents(
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieve logged prompt injection threats and cybersecurity incidents.
    """
    return await crud.get_security_incidents(db=db, skip=skip, limit=limit)


@api_router.get("/security/attack-map")
async def get_attack_map(
    minutes: int = 1440,
    limit: int = 200,
    db: AsyncSession = Depends(get_db),
):
    """
    Geolocated security incidents for the live attack map (poll for near real time).
    """
    import datetime
    incidents = await crud.get_security_incidents(db=db, skip=0, limit=max(1, min(limit, 500)))
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=max(1, minutes))
    points = []
    by_country: dict = {}
    by_type: dict = {}
    for inc in incidents:
        try:
            ts = datetime.datetime.fromisoformat(inc["created_at"])
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=datetime.timezone.utc)
            if ts < cutoff:
                continue
        except Exception:
            pass
        geo = await geolocate(inc.get("client_ip") or "")
        points.append({
            "id": inc["id"],
            "created_at": inc["created_at"],
            "attack_type": inc["attack_type"],
            "risk_score": inc["risk_score"],
            "action": inc["action_taken"],
            "client_ip": inc.get("client_ip"),
            **geo,
        })
        by_country[geo["country"]] = by_country.get(geo["country"], 0) + 1
        by_type[inc["attack_type"]] = by_type.get(inc["attack_type"], 0) + 1
    return {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "total": len(points),
        "points": points,
        "by_country": sorted(({"country": k, "count": v} for k, v in by_country.items()), key=lambda x: -x["count"]),
        "by_type": sorted(({"attack_type": k, "count": v} for k, v in by_type.items()), key=lambda x: -x["count"]),
    }
