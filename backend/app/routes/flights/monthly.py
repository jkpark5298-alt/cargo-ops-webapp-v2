"""Monthly Scheduled Flight API"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.services.aircraft_registration import (
    _aircraft_registration_flight_date_key,
    _aircraft_registration_key,
    _build_aircraft_registration_lookup,
    _save_aircraft_registrations,
)
from app.services.api_auth import require_api_token
from app.services.monthly_schedule import (
    _api_checks,
    _apply_afocs_times,
    _assignee_to_client,
    _delete_monthly_flight,
    _last_api_refresh_iso,
    _filter_rows_by_date,
    _list_assignees,
    _list_flights,
    _list_window_cached,
    _maybe_refresh_monthly_api,
    _monthly_title,
    _purge_outside_window,
    _purge_outside_window_if_due,
    _retention_window,
    _save_assignees,
    _save_monthly_flights,
    _set_assignee_slot,
    _set_shift_override,
    _to_client,
)

router = APIRouter()


class MonthlyFlightRecord(BaseModel):
    flight: str
    skdTime: str
    flightDate: Optional[str] = None
    departureCode: str = ""
    arrivalCode: str = ""
    registrationNo: str = ""


class MonthlySaveRequest(BaseModel):
    records: List[MonthlyFlightRecord] = Field(default_factory=list)
    # True: 올린 일자의 기존 편 중 이번 목록에 없는 편은 지운다(월간 SKD 재업로드). 한 줄 수정은 False.
    replaceDates: bool = True
    source: str = "manual"


class AfocsTimeItem(BaseModel):
    flight: str
    date: str
    time: str  # HH:mm — 등록번호/AFOCS 엑셀의 ETD/ETA(변경 시각)
    departureCode: str = ""
    arrivalCode: str = ""
    registrationNo: str = ""


class AfocsTimesRequest(BaseModel):
    items: List[AfocsTimeItem] = Field(default_factory=list)


class AssigneeSlotRequest(BaseModel):
    recordKey: str
    slot: str = ""


class ShiftOverrideRequest(BaseModel):
    recordKey: str
    # '' = 시간 기준 자동, 'YYYY-MM-DD|A/C/S' = 그 업무일자의 그 조에 표시
    shift: str = ""


class AssigneeNamesRequest(BaseModel):
    flightDate: str
    shift: str
    nameA: str = ""
    nameB: str = ""
    nameC: str = ""
    slotCount: int = 2


def _fill_registrations_from_records(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """③ 등록번호 / AFOCS 등록 기록(일자+편명[+노선])이 있으면 월간 SKD 값보다 우선해 보여 준다.
    기록이 없으면 월간 SKD 값을 그대로 쓴다. 월간 SKD를 올릴 때 저장되는 등록기호도 같은 기록에 들어가므로
    가장 최근에 저장한 값이 이긴다. 편명만 일치하는 값은 쓰지 않는다(날짜마다 기재가 다를 수 있음)."""
    if not rows:
        return rows
    try:
        lookup = _build_aircraft_registration_lookup()
    except Exception:
        return rows
    if not lookup:
        return rows
    out: List[Dict[str, Any]] = []
    for row in rows:
        date = row.get("flight_date", "")
        flight = row.get("flight", "")
        found = lookup.get(
            _aircraft_registration_key(date, flight, row.get("departure_code", ""), row.get("arrival_code", ""))
        ) or lookup.get(_aircraft_registration_flight_date_key(date, flight))
        out.append({**row, "registration_no": found} if found else row)
    return out


def _storage_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=503, detail=f"월간 SKD 저장소 오류: {exc}")


@router.get("/monthly-schedule")
async def get_monthly_schedule(
    start: Optional[str] = None,
    end: Optional[str] = None,
    refresh: bool = False,
    force: bool = False,
) -> Dict[str, Any]:
    window_start, window_end, month_last = _retention_window()
    refresh_result = None
    try:
        _purge_outside_window_if_due()
        if refresh:
            # 화면을 열 때 오늘~3일 뒤 편을 인천 API 최신값으로 갱신(3분 안에 다시 열면 생략).
            # force(새로고침 버튼)면 간격과 관계없이 바로 다시 조회한다.
            refresh_result = await _maybe_refresh_monthly_api(0 if force else 3)
        # 보관 기간 전체를 캐시에서 한 번만 읽고(저장·API 반영 때 캐시가 비워짐) 요청한 기간만 걸러 낸다.
        all_flights, all_assignees = _list_window_cached()
        flights = _filter_rows_by_date(all_flights, start, end)
        assignees = _filter_rows_by_date(all_assignees, start, end)
        # 짝 점검은 연결할 행이 모두 필요하므로 전체 기간으로 계산한다
        checks = _api_checks(all_flights)
    except RuntimeError as exc:
        raise _storage_error(exc) from exc
    except Exception as exc:  # Supabase 통신 오류 등
        raise _storage_error(exc) from exc
    return {
        "success": True,
        "title": _monthly_title(),
        "window": {"start": window_start, "end": window_end, "monthLast": month_last},
        "flights": [
            {**_to_client(r), **({"apiCheck": checks[r["record_key"]]} if r.get("record_key") in checks else {})}
            for r in _fill_registrations_from_records(flights)
        ],
        "assignees": [_assignee_to_client(r) for r in assignees],
        "apiRefreshedAt": _last_api_refresh_iso(),
        "refresh": refresh_result,
    }


@router.post("/monthly-schedule", dependencies=[Depends(require_api_token)])
async def save_monthly_schedule(payload: MonthlySaveRequest) -> Dict[str, Any]:
    try:
        result = _save_monthly_flights([r.dict() for r in payload.records], payload.replaceDates, payload.source)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"월간 SKD 저장 실패: {exc}") from exc

    # 등록기호는 기존 등록기록에도 저장 → ③ 등록번호 / AFOCS, 초기화면 Schedule Flight 에서도 사용
    registrations = result.pop("registrations", [])
    registration_saved = 0
    if registrations:
        try:
            _save_aircraft_registrations(registrations, "merge")
            registration_saved = len(registrations)
            from app.services.schedule_monitor import _refresh_schedule_rooms_with_aircraft_registrations

            _refresh_schedule_rooms_with_aircraft_registrations()
        except Exception as exc:
            result["registrationError"] = str(exc)
    return {"success": True, **result, "registrationSaved": registration_saved}


@router.post("/monthly-schedule/afocs-times", dependencies=[Depends(require_api_token)])
async def apply_monthly_afocs_times(payload: AfocsTimesRequest) -> Dict[str, Any]:
    """등록번호/AFOCS 엑셀 업로드의 일자·ETD/ETA 를 월간 SKD 보다 우선해 반영(마지막 업로드 우선)."""
    try:
        result = _apply_afocs_times([i.dict() for i in payload.items])
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"월간 SKD 시각 반영 실패: {exc}") from exc
    return {"success": True, **result}


@router.delete("/monthly-schedule/{record_key:path}", dependencies=[Depends(require_api_token)])
async def delete_monthly_schedule_flight(record_key: str, moveTo: str = "") -> Dict[str, Any]:
    try:
        _delete_monthly_flight(record_key, moveTo)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"삭제 실패: {exc}") from exc
    return {"success": True}


@router.post("/monthly-schedule/assignee-slot", dependencies=[Depends(require_api_token)])
async def set_monthly_assignee_slot(payload: AssigneeSlotRequest) -> Dict[str, Any]:
    try:
        updated = _set_assignee_slot(payload.recordKey, payload.slot)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="해당 편을 찾을 수 없습니다.")
    return {"success": True, "flight": _to_client(updated)}


@router.post("/monthly-schedule/shift", dependencies=[Depends(require_api_token)])
async def set_monthly_shift(payload: ShiftOverrideRequest) -> Dict[str, Any]:
    try:
        updated = _set_shift_override(payload.recordKey, payload.shift)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="해당 편을 찾을 수 없습니다.")
    return {"success": True, "flight": _to_client(updated)}


@router.post("/monthly-schedule/assignees", dependencies=[Depends(require_api_token)])
async def save_monthly_assignees(payload: AssigneeNamesRequest) -> Dict[str, Any]:
    try:
        row = _save_assignees(payload.flightDate, payload.shift, payload.nameA, payload.nameB, payload.nameC, payload.slotCount)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"success": True, "assignee": _assignee_to_client(row)}


@router.post("/monthly-schedule/refresh-api", dependencies=[Depends(require_api_token)])
async def refresh_monthly_schedule_api() -> Dict[str, Any]:
    result = await _maybe_refresh_monthly_api(0)
    return {"success": True, "result": result, "apiRefreshedAt": _last_api_refresh_iso()}
