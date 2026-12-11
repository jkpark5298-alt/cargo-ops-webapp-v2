"""푸시 구독·테스트 API"""

from __future__ import annotations

from typing import Any, Dict, List
import os

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from app.routes.flights.models import PushSubscriptionRequest, TestPushRequest
from app.services.flight_common import _now_kst_iso
from app.services.api_auth import require_api_token
from app.services.notification_store import (
    _broadcast_web_push,
    _clear_push_expired,
    _recent_expired_devices,
    _read_push_subscriptions,
    _write_push_subscriptions,
)
router = APIRouter()


@router.get("/push-public-key")
async def get_push_public_key() -> Dict[str, Any]:
    public_key = os.getenv("WEB_PUSH_PUBLIC_KEY", "").strip()
    return {
        "success": True,
        "configured": bool(public_key),
        "publicKey": public_key,
    }


@router.post("/push-subscriptions", dependencies=[Depends(require_api_token)])
async def save_push_subscription(payload: PushSubscriptionRequest) -> Dict[str, Any]:
    subscription = dict(payload.subscription or {})
    endpoint = str(subscription.get("endpoint") or "")

    if not endpoint:
        raise HTTPException(status_code=400, detail="Push subscription endpoint가 없습니다.")

    items = _read_push_subscriptions()
    next_item = {
        "subscription": subscription,
        "userAgent": payload.userAgent or "",
        "deviceName": payload.deviceName or "",
        "savedAt": _now_kst_iso(),
    }

    filtered = [
        item
        for item in items
        if str((item.get("subscription") or {}).get("endpoint") or "") != endpoint
    ]

    filtered.insert(0, next_item)
    _write_push_subscriptions(filtered[:20])
    _clear_push_expired(payload.userAgent)

    return {
        "success": True,
        "count": len(filtered[:20]),
    }


@router.get("/push-health")
async def push_health() -> JSONResponse:
    """기기 연결 감시용(cron-job.org가 하루 한 번 부른다).
    기기가 푸시 구독을 만료시켜 명단에서 빠졌는데 아직 다시 연결되지 않았으면 503을 돌려준다.
    → cron-job.org가 '실패' 메일을 보내서, 앱을 한 번 열어 다시 연결하라고 알려 준다.
    기기 종류와 시각만 알려 주고 구독 정보는 내보내지 않는다."""
    expired = _recent_expired_devices()
    if expired:
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "message": "알림 연결이 끊긴 기기가 있습니다. 그 기기에서 Cargo Ops 앱을 한 번 열어 주세요.",
                "devices": expired,
            },
        )
    return JSONResponse(content={"success": True, "message": "모든 기기 연결 정상"})


@router.get("/push-subscriptions/count")
async def get_push_subscription_count() -> Dict[str, Any]:
    return {
        "success": True,
        "count": len(_read_push_subscriptions()),
    }


@router.post("/push-test", dependencies=[Depends(require_api_token)])
async def send_test_push(payload: TestPushRequest) -> Dict[str, Any]:
    items = _read_push_subscriptions()

    if not items:
        raise HTTPException(status_code=400, detail="저장된 Push 구독 정보가 없습니다.")

    message = {
        "title": payload.title,
        "body": payload.body,
        "url": payload.url,
    }

    result = _broadcast_web_push(message)

    return {
        "success": result["sent"] > 0,
        "sent": result["sent"],
        "failed": result["failed"],
        "removed": result["removed"],
        "errors": result["errors"],
    }
