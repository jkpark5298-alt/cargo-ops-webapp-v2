"""알림 기록·푸시 구독·자동 푸시 상태 저장과 웹푸시 발송"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import json
import os

from fastapi import HTTPException
from pywebpush import webpush

from app.services.flight_alerts import (
    _first_change_line,
    _format_history_change_line,
    _format_history_checked_time,
    _format_route_spaced,
    _format_status_time_line,
)
from app.services.flight_common import (
    AUTO_PUSH_DEFAULT_INTERVAL_MINUTES,
    AUTO_PUSH_STATUS_FILE,
    NOTIFICATION_HISTORY_FILE,
    PUSH_SUBSCRIPTIONS_FILE,
    _now_kst_iso,
    _supabase_request,
    _supabase_usage_enabled,
)

# Supabase 영구 저장(app_state_documents 테이블). 테이블이 없거나 장애면 /tmp 파일만 사용한다.
_DOC_HISTORY = "notification_history"
_DOC_SUBSCRIPTIONS = "push_subscriptions"
_DOC_AUTO_STATUS = "auto_push_status"
# 기기 종류(iPhone 등) → 구독이 만료돼 명단에서 빠진 시각. 같은 종류 기기가 다시 연결되면 지운다.
_DOC_PUSH_EXPIRED = "push_expired"
# 이 기간이 지난 끊김 기록은 더 알리지 않는다(쓰지 않는 옛 기기가 계속 경고를 내지 않도록).
_PUSH_EXPIRED_NOTICE_DAYS = 7


def _read_state_document(doc_key: str) -> Optional[Any]:
    """Supabase 에 저장된 문서(payload)를 읽는다. 없거나 실패하면 None → 호출부가 파일로 대체."""
    if not _supabase_usage_enabled():
        return None
    try:
        rows = _supabase_request(
            "GET",
            f"/rest/v1/app_state_documents?doc_key=eq.{doc_key}&select=payload&limit=1",
        )
    except Exception:
        return None
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0].get("payload")
    return None


def _write_state_document(doc_key: str, payload: Any) -> None:
    """Supabase 에 문서를 저장한다(실패해도 파일 저장은 이미 끝난 상태라 서비스는 계속)."""
    if not _supabase_usage_enabled():
        return
    try:
        _supabase_request(
            "POST",
            "/rest/v1/app_state_documents?on_conflict=doc_key",
            {"doc_key": doc_key, "payload": payload, "updated_at": _now_kst_iso()},
            {"Prefer": "resolution=merge-duplicates,return=minimal"},
        )
    except Exception:
        pass
def _read_notification_history() -> List[Dict[str, Any]]:
    remote = _read_state_document(_DOC_HISTORY)
    if isinstance(remote, dict) and isinstance(remote.get("items"), list):
        return remote["items"]
    try:
        if not NOTIFICATION_HISTORY_FILE.exists():
            return []

        data = json.loads(NOTIFICATION_HISTORY_FILE.read_text(encoding="utf-8"))
        items = data.get("items")
        return items if isinstance(items, list) else []
    except Exception:
        return []


def _write_notification_history(items: List[Dict[str, Any]]) -> None:
    NOTIFICATION_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    NOTIFICATION_HISTORY_FILE.write_text(
        json.dumps({"items": items[:100]}, ensure_ascii=False),
        encoding="utf-8",
    )
    _write_state_document(_DOC_HISTORY, {"items": items[:100]})


def _append_notification_history(
    changed_items: List[Dict[str, Any]],
    room: Optional[Dict[str, Any]] = None,
    source: str = "자동 알림",
) -> List[Dict[str, Any]]:
    if not changed_items:
        return _read_notification_history()

    checked_at = _now_kst_iso()
    new_items: List[Dict[str, Any]] = []

    for index, item in enumerate(changed_items[:20]):
        flight = str(item.get("flight") or "Schedule Flight")
        route = _format_route_spaced(item.get("route") or "")
        changes = item.get("changes") if isinstance(item.get("changes"), list) else []
        change_lines = [_format_history_change_line(change) for change in changes[:3]]
        change_lines = [line for line in change_lines if line]

        description_lines = []
        if route:
            description_lines.append(route)

        time_change_line = _first_change_line(change_lines, "운항시각")
        status_change_line = _first_change_line(change_lines, "상태")
        gate_change_line = _first_change_line(change_lines, "게이트")
        terminal_change_line = _first_change_line(change_lines, "터미널")

        if status_change_line:
            description_lines.append(status_change_line)
            status_time_line = _format_status_time_line(item)
            if status_time_line:
                description_lines.append(status_time_line)
        elif time_change_line:
            description_lines.append(time_change_line)
            schedule_short = str(item.get("scheduleTimeShort") or "").strip()
            if schedule_short:
                description_lines.append(f"스케줄 {schedule_short}")
        else:
            description_lines.extend(
                [line for line in [gate_change_line, terminal_change_line] if line]
                or change_lines
                or ["운항 정보 변경"]
            )

        # 시간·상태 변경과 함께 게이트가 바뀌었으면 게이트 줄도 같이 보여 준다(게이트만 바뀐 경우는 위에서 이미 추가됨).
        if gate_change_line and gate_change_line not in description_lines:
            description_lines.append(gate_change_line)

        description_lines.append(f"발생 {_format_history_checked_time(checked_at)} KST")

        new_items.append(
            {
                "key": f"server-{checked_at}-{index}-{flight}",
                "flight": flight,
                "route": route,
                "changes": changes,
                "title": f"{flight} 운항 정보 변경",
                "description": "\n".join(description_lines),
                "checkedAt": checked_at.replace("T", " "),
                "roomName": "서버 알림",
            }
        )

    existing = _read_notification_history()
    merged = new_items + existing
    seen: set[str] = set()
    deduped: List[Dict[str, Any]] = []

    for item in merged:
        dedupe_key = f"{item.get('title')}|{item.get('description')}|{item.get('checkedAt')}"
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        deduped.append(item)

    _write_notification_history(deduped)
    return deduped


def _read_push_subscriptions() -> List[Dict[str, Any]]:
    remote = _read_state_document(_DOC_SUBSCRIPTIONS)
    if isinstance(remote, dict) and isinstance(remote.get("items"), list):
        return remote["items"]
    try:
        if not PUSH_SUBSCRIPTIONS_FILE.exists():
            return []

        data = json.loads(PUSH_SUBSCRIPTIONS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write_push_subscriptions(items: List[Dict[str, Any]]) -> None:
    PUSH_SUBSCRIPTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PUSH_SUBSCRIPTIONS_FILE.write_text(
        json.dumps(items, ensure_ascii=False),
        encoding="utf-8",
    )
    _write_state_document(_DOC_SUBSCRIPTIONS, {"items": items})


def _read_auto_push_status() -> Dict[str, Any]:
    default_enabled = os.getenv("AUTO_PUSH_ENABLED", "true").lower() != "false"
    default_status: Dict[str, Any] = {
        "enabled": default_enabled,
        "intervalMinutes": AUTO_PUSH_DEFAULT_INTERVAL_MINUTES,
        "lastRunAt": "",
        "lastMessage": "Schedule Flight 기준 자동 변경 확인 대기 중",
        "lastResult": None,
    }

    remote = _read_state_document(_DOC_AUTO_STATUS)
    if isinstance(remote, dict) and remote:
        return {**default_status, **remote}

    try:
        if not AUTO_PUSH_STATUS_FILE.exists():
            return default_status

        data = json.loads(AUTO_PUSH_STATUS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default_status

        return {**default_status, **data}
    except Exception:
        return default_status


def _write_auto_push_status(status: Dict[str, Any]) -> Dict[str, Any]:
    AUTO_PUSH_STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    AUTO_PUSH_STATUS_FILE.write_text(
        json.dumps(status, ensure_ascii=False),
        encoding="utf-8",
    )
    _write_state_document(_DOC_AUTO_STATUS, status)
    return status


def _update_auto_push_status(**updates: Any) -> Dict[str, Any]:
    status = _read_auto_push_status()
    status.update(updates)
    return _write_auto_push_status(status)


def _get_vapid_settings() -> tuple[str, str, str]:
    public_key = os.getenv("WEB_PUSH_PUBLIC_KEY", "").strip()
    private_key = os.getenv("WEB_PUSH_PRIVATE_KEY", "").strip()
    subject = os.getenv("WEB_PUSH_SUBJECT", "mailto:admin@example.com").strip()

    if not public_key or not private_key:
        raise HTTPException(
            status_code=400,
            detail="WEB_PUSH_PUBLIC_KEY 또는 WEB_PUSH_PRIVATE_KEY 환경변수가 없습니다.",
        )

    return public_key, private_key, subject


def _is_gone_push_error(exc: Exception) -> bool:
    """푸시 서버가 '이 구독은 더 이상 없다(404/410)'고 답한 오류인지 확인한다."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status in (404, 410):
        return True
    text = str(exc).lower()
    return "410" in text and "gone" in text or "unsubscribed" in text or "expired" in text


def _device_kind(user_agent: Any) -> str:
    """User-Agent로 기기 종류를 나눈다. 끊김 알림에 '어느 기기'인지 보여 주는 용도."""
    ua = str(user_agent or "")
    if "iPhone" in ua or "iPod" in ua:
        return "iPhone"
    if "iPad" in ua:
        return "iPad"
    if "Android" in ua:
        return "Android"
    if "Windows" in ua:
        return "Windows PC"
    if "Macintosh" in ua or "Mac OS X" in ua:
        return "Mac"
    return "기타 기기"


def _read_push_expired() -> Dict[str, str]:
    remote = _read_state_document(_DOC_PUSH_EXPIRED)
    return {str(k): str(v) for k, v in remote.items()} if isinstance(remote, dict) else {}


def _mark_push_expired(user_agents: List[Any]) -> None:
    """푸시 서버가 '구독 없음(404/410)'이라고 답해 명단에서 지운 기기를 기록한다."""
    if not user_agents:
        return
    expired = _read_push_expired()
    now = _now_kst_iso()
    for ua in user_agents:
        expired[_device_kind(ua)] = now
    _write_state_document(_DOC_PUSH_EXPIRED, expired)


def _clear_push_expired(user_agent: Any) -> None:
    """기기가 다시 연결되면 같은 종류 기기의 끊김 기록을 지운다(기록이 있을 때만 쓴다)."""
    expired = _read_push_expired()
    kind = _device_kind(user_agent)
    if kind in expired:
        expired.pop(kind, None)
        _write_state_document(_DOC_PUSH_EXPIRED, expired)


def _recent_expired_devices() -> List[Dict[str, str]]:
    """연결이 끊긴 채 아직 다시 연결되지 않은 기기 목록(최근 7일)."""
    from datetime import datetime, timedelta

    from app.services.flight_common import _now_kst

    cutoff = _now_kst() - timedelta(days=_PUSH_EXPIRED_NOTICE_DAYS)
    result: List[Dict[str, str]] = []
    for device, at in _read_push_expired().items():
        try:
            when = datetime.fromisoformat(at).replace(tzinfo=None)
        except ValueError:
            continue
        if when > cutoff:
            result.append({"device": device, "at": at})
    return result


def _broadcast_web_push(payload: Dict[str, Any]) -> Dict[str, Any]:
    """저장된 모든 구독에 푸시를 보내고, 만료된 구독(404/410)은 목록에서 지운다."""
    sent = 0
    failed = 0
    errors: List[str] = []
    gone: set[str] = set()

    for item in _read_push_subscriptions():
        subscription = item.get("subscription") or {}
        try:
            _send_web_push(subscription, payload)
            sent += 1
        except Exception as exc:  # WebPushException 포함
            failed += 1
            errors.append(str(exc))
            if _is_gone_push_error(exc):
                endpoint = str(subscription.get("endpoint") or "")
                if endpoint:
                    gone.add(endpoint)

    removed = 0
    if gone:
        current = _read_push_subscriptions()
        _mark_push_expired(
            [
                item.get("userAgent")
                for item in current
                if str((item.get("subscription") or {}).get("endpoint") or "") in gone
            ]
        )
        kept = [
            item
            for item in current
            if str((item.get("subscription") or {}).get("endpoint") or "") not in gone
        ]
        removed = len(current) - len(kept)
        if removed:
            _write_push_subscriptions(kept)

    return {"sent": sent, "failed": failed, "errors": errors[:3], "removed": removed}


def _send_web_push(subscription: Dict[str, Any], payload: Dict[str, Any]) -> None:
    _, private_key, subject = _get_vapid_settings()

    webpush(
        subscription_info=subscription,
        data=json.dumps(payload, ensure_ascii=False),
        vapid_private_key=private_key,
        vapid_claims={"sub": subject},
    )
