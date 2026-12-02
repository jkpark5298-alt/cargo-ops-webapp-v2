"""Monthly Scheduled Flight — 월간 SKD(편명·등록기호·출도착·ETD/ETA) 저장과 인천 API 최신값 반영

- 저장소: Supabase `monthly_schedule_flights`, `monthly_schedule_assignees` (설정이 없으면 /tmp 파일)
- 보관 기간: 현재 달 1일 ~ 다음 달 2일(한국 시각). 그 밖의 기록은 저장·조회 때 지운다.
- 인천 API 는 오늘 기준 약 ±3일만 제공하므로, 오늘~3일 뒤(S조가 다음 날 새벽까지 걸쳐서) 편만 최신값을 반영한다.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import json
import os
import re
import time
import urllib.parse

from app.services.flight_common import (
    _now_kst,
    _now_kst_iso,
    _supabase_request as _raw_supabase_request,
    _supabase_usage_enabled,
)

MONTHLY_FILE = Path(os.getenv("MONTHLY_SCHEDULE_FILE", "/tmp/cargo_ops_monthly_schedule.json"))
_FLIGHTS_PATH = "/rest/v1/monthly_schedule_flights"
_ASSIGNEES_PATH = "/rest/v1/monthly_schedule_assignees"
_PAGE_SIZE = 1000
SHIFTS = ("A", "C", "S")
SLOTS = ("A", "B", "C")
API_REFRESH_DAYS_AHEAD = 3

_last_api_refresh: Dict[str, Any] = {"at": None, "result": None}
# 편별 조 지정 열(shift_override) 유무: Supabase 에서 읽은 행으로 판단한다(SQL 미실행이면 False).
_SHIFT_COLUMN: Optional[bool] = None

# ── 조회 캐시 (Supabase 전송량 절약) ─────────────────────────────────────
# 월간 표 조회(GET /monthly-schedule)는 화면마다 반복되므로, 보관 기간 전체의 편·담당을 서버 메모리에 잠시 둔다.
# 이 모듈을 거치는 저장·삭제(인천 API 반영 포함)가 있으면 바로 비운다. 서버는 uvicorn 프로세스 하나라서 메모리 캐시로 충분하다.
_LIST_CACHE_SECONDS = 600.0
_list_cache: Dict[str, Any] = {"key": None, "flights": None, "assignees": None, "expires": 0.0, "gen": 0}
# 보관 기간 밖 기록 정리는 조회마다 하지 않고 이 간격으로만 한다(조회는 어차피 기간 안만 읽는다).
_PURGE_INTERVAL_SECONDS = 3600.0
_last_purge: Dict[str, float] = {"at": 0.0}
# 편 저장·삭제(_upsert_rows/_delete_keys)는 캐시를 통째로 비우지 않고 바뀐 날짜만 다시 읽어 고친다.
# (인천 API 반영은 바뀐 값이 없어도 반영 시각을 저장하므로, 통째로 비우면 몇 분마다 한 달치를 다시 읽게 된다)
_cache_patch: Dict[str, bool] = {"active": False}


def _invalidate_list_cache() -> None:
    _list_cache.update({"key": None, "flights": None, "assignees": None, "expires": 0.0, "gen": _list_cache["gen"] + 1})


def _supabase_request(
    method: str,
    path: str,
    payload: Any = None,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Any:
    """Supabase 요청. 쓰기(GET 이외)를 하면 조회 캐시를 비운다(실패하면 언제나 비운다).
    단, 편 저장·삭제 중에는 비우지 않고 끝난 뒤 바뀐 날짜만 다시 읽는다(_refresh_cached_dates)."""
    write = str(method).upper() != "GET"
    try:
        result = _raw_supabase_request(method, path, payload, extra_headers)
    except Exception:
        if write:
            _invalidate_list_cache()
        raise
    if write and not _cache_patch["active"]:
        _invalidate_list_cache()
    return result


def _refresh_cached_dates(dates: Any) -> None:
    """캐시에 있는 편 중 해당 날짜 범위만 Supabase 에서 다시 읽어 바꾼다(한 달치 대신 며칠치만 읽음)."""
    _list_cache["gen"] += 1  # 이 사이에 시작된 조회가 옛 값을 캐시에 넣지 않게
    cached = _list_cache["flights"]
    dates = sorted(d for d in dates if d)
    if cached is None or not dates:
        return
    low, high = dates[0], dates[-1]
    try:
        fresh = _list_flights(low, high)
    except Exception:
        _invalidate_list_cache()
        return
    kept = [r for r in cached if not (low <= r.get("flight_date", "") <= high)]
    _list_cache["flights"] = sorted(
        kept + fresh, key=lambda r: (str(r.get("skd_time") or ""), str(r.get("record_key") or ""))
    )
_SHIFT_OVERRIDE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\|[ACS]$")


def _ts() -> str:
    """timestamptz 칸에 넣을 한국 시각(+09:00 포함 — 없으면 UTC 로 해석된다)."""
    return _now_kst_iso() + "+09:00"


# ── 기간 ────────────────────────────────────────────────────────────────
def _retention_window(today: Optional[date] = None) -> Tuple[str, str, str]:
    """(보관 시작일, 보관 종료일, 이번 달 말일). 현재 달 1일 ~ 다음 달 2일."""
    today = today or _now_kst().date()
    start = today.replace(day=1)
    next_first = (start + timedelta(days=32)).replace(day=1)
    end = next_first + timedelta(days=1)
    month_last = next_first - timedelta(days=1)
    return start.isoformat(), end.isoformat(), month_last.isoformat()


def _monthly_title(today: Optional[date] = None) -> str:
    start, _end, month_last = _retention_window(today)
    s = datetime.strptime(start, "%Y-%m-%d")
    e = datetime.strptime(month_last, "%Y-%m-%d")
    return f"Monthly Scheduled Flight('{s:%y}.{s.month}.{s.day}~{e.month}.{e.day})"


# ── 정규화 ──────────────────────────────────────────────────────────────
def _norm_flight(value: Any) -> str:
    text = re.sub(r"[\s\-]+", "", str(value or "")).upper()
    match = re.match(r"^([A-Z]{2})0*(\d{1,4})$", text)
    return f"{match.group(1)}{match.group(2)}" if match else text


def _norm_code(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _norm_hl(value: Any) -> str:
    text = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    if re.fullmatch(r"\d{4,5}", text):
        text = f"HL{text}"
    return text if re.fullmatch(r"HL\d{4,5}", text) else ""


def _norm_datetime(value: Any) -> str:
    """'2026-11-06 23:15', '2026/11/06 23:15', '20261106 2315', '202611062315' → '2026-11-06 23:15'."""
    text = str(value or "").strip().replace("T", " ").replace(".", "-").replace("/", "-")
    match = re.match(r"^(\d{4})-?(\d{1,2})-?(\d{1,2})\s*(\d{1,2}):?(\d{2})", text)
    if not match:
        return ""
    y, mo, d, h, mi = (int(part) for part in match.groups())
    try:
        return datetime(y, mo, d, h, mi).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ""


def _record_key(flight_date: str, flight: str, dep: str, arr: str) -> str:
    return f"{flight_date}|{flight}|{dep}|{arr}"


def _normalize_record(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    flight = _norm_flight(raw.get("flight"))
    skd_time = _norm_datetime(raw.get("skdTime") or raw.get("skd_time"))
    if not re.fullmatch(r"KJ\d{2,4}", flight) or not skd_time:
        return None
    flight_date = str(raw.get("flightDate") or raw.get("flight_date") or skd_time[:10]).strip()[:10]
    dep = _norm_code(raw.get("departureCode") or raw.get("departure_code"))
    arr = _norm_code(raw.get("arrivalCode") or raw.get("arrival_code"))
    # KJ 편은 인천(ICN) 출발 또는 도착이므로 한쪽만 있으면 다른 쪽을 채운다
    if dep and dep != "ICN" and not arr:
        arr = "ICN"
    elif arr and arr != "ICN" and not dep:
        dep = "ICN"
    return {
        "record_key": _record_key(flight_date, flight, dep, arr),
        "flight_date": flight_date,
        "flight": flight,
        "departure_code": dep,
        "arrival_code": arr,
        "skd_time": skd_time,
        "registration_no": _norm_hl(raw.get("registrationNo") or raw.get("registration_no")),
        "assignee_slot": str(raw.get("assigneeSlot") or raw.get("assignee_slot") or "").strip().upper()[:1],
        "api_time": str(raw.get("api_time") or ""),
        "api_sched_time": str(raw.get("api_sched_time") or ""),
        "api_remark": str(raw.get("api_remark") or ""),
        "api_gate": str(raw.get("api_gate") or ""),
        "api_updated_at": raw.get("api_updated_at"),
        "source": str(raw.get("source") or "manual")[:20],
        "updated_at": _ts(),
    }


def _to_client(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "recordKey": row.get("record_key", ""),
        "flightDate": row.get("flight_date", ""),
        "flight": row.get("flight", ""),
        "departureCode": row.get("departure_code", ""),
        "arrivalCode": row.get("arrival_code", ""),
        "skdTime": row.get("skd_time", ""),
        "registrationNo": row.get("registration_no", ""),
        "assigneeSlot": row.get("assignee_slot", ""),
        "shiftOverride": row.get("shift_override", "") or "",
        "apiTime": row.get("api_time", ""),
        "apiSchedTime": row.get("api_sched_time", ""),
        "apiRemark": row.get("api_remark", ""),
        "apiGate": row.get("api_gate", ""),
        "apiUpdatedAt": row.get("api_updated_at") or "",
        "source": row.get("source", ""),
    }


# ── 파일 저장소(Supabase 미설정 시) ─────────────────────────────────────
def _read_file() -> Dict[str, Any]:
    try:
        data = json.loads(MONTHLY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("flights", {})
            data.setdefault("assignees", {})
            return data
    except Exception:
        pass
    return {"flights": {}, "assignees": {}}


def _write_file(data: Dict[str, Any]) -> None:
    MONTHLY_FILE.parent.mkdir(parents=True, exist_ok=True)
    MONTHLY_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# ── 조회·저장 ───────────────────────────────────────────────────────────
def _purge_outside_window() -> None:
    start, end, _ = _retention_window()
    if _supabase_usage_enabled():
        for path in (_FLIGHTS_PATH, _ASSIGNEES_PATH):
            _supabase_request("DELETE", f"{path}?or=(flight_date.lt.{start},flight_date.gt.{end})")
        return
    data = _read_file()
    data["flights"] = {k: v for k, v in data["flights"].items() if start <= v.get("flight_date", "") <= end}
    data["assignees"] = {k: v for k, v in data["assignees"].items() if start <= v.get("flight_date", "") <= end}
    _write_file(data)


def _purge_outside_window_if_due() -> None:
    """조회 화면용: 보관 기간 밖 기록 정리를 1시간에 한 번만 한다."""
    now = time.monotonic()
    if _last_purge["at"] and now - _last_purge["at"] < _PURGE_INTERVAL_SECONDS:
        return
    _last_purge["at"] = now
    _purge_outside_window()


def _filter_rows_by_date(rows: List[Dict[str, Any]], start: Optional[str], end: Optional[str]) -> List[Dict[str, Any]]:
    return [r for r in rows if (not start or r.get("flight_date", "") >= start) and (not end or r.get("flight_date", "") <= end)]


def _list_window_cached() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """보관 기간 전체의 편·담당 (조회 화면용, Supabase 일 때만 캐시)."""
    if not _supabase_usage_enabled():
        return _list_flights(), _list_assignees()
    w_start, w_end, _ = _retention_window()
    key = f"{w_start}|{w_end}"
    cached_flights = _list_cache["flights"]
    if _list_cache["key"] == key and cached_flights is not None and _list_cache["expires"] > time.monotonic():
        return [dict(r) for r in cached_flights], [dict(r) for r in _list_cache["assignees"]]
    gen = _list_cache["gen"]
    flights = _list_flights()
    assignees = _list_assignees()
    # 읽는 사이에 저장이 있었으면(세대가 바뀜) 캐시에 넣지 않는다
    if _list_cache["gen"] == gen:
        _list_cache.update(
            {"key": key, "flights": flights, "assignees": assignees, "expires": time.monotonic() + _LIST_CACHE_SECONDS}
        )
    return [dict(r) for r in flights], [dict(r) for r in assignees]


def _note_shift_column(rows: List[Dict[str, Any]]) -> None:
    global _SHIFT_COLUMN
    if rows:
        _SHIFT_COLUMN = "shift_override" in rows[0]


def _list_flights(start: Optional[str] = None, end: Optional[str] = None) -> List[Dict[str, Any]]:
    w_start, w_end, _ = _retention_window()
    start = max(start or w_start, w_start)
    end = min(end or w_end, w_end)
    if _supabase_usage_enabled():
        rows: List[Dict[str, Any]] = []
        offset = 0
        while True:
            query = urllib.parse.urlencode(
                {"select": "*", "order": "skd_time.asc,record_key.asc", "limit": str(_PAGE_SIZE), "offset": str(offset)}
            )
            page = _supabase_request(
                "GET", f"{_FLIGHTS_PATH}?flight_date=gte.{start}&flight_date=lte.{end}&{query}"
            )
            if not isinstance(page, list):
                raise RuntimeError("월간 SKD 저장소 응답 형식이 올바르지 않습니다.")
            rows.extend(r for r in page if isinstance(r, dict))
            if len(page) < _PAGE_SIZE:
                _note_shift_column(rows)
                return rows
            offset += _PAGE_SIZE
    data = _read_file()
    rows = [v for v in data["flights"].values() if start <= v.get("flight_date", "") <= end]
    return sorted(rows, key=lambda r: r.get("skd_time", ""))


def _upsert_rows(rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    if _supabase_usage_enabled():
        # shift_override 열이 있을 때만 보낸다(열이 없는데 보내면 저장 전체가 실패한다)
        if _SHIFT_COLUMN:
            rows = [{**r, "shift_override": r.get("shift_override", "")} for r in rows]
        else:
            rows = [{k: v for k, v in r.items() if k != "shift_override"} for r in rows]
        _cache_patch["active"] = True
        try:
            for i in range(0, len(rows), 200):
                _supabase_request(
                    "POST",
                    f"{_FLIGHTS_PATH}?on_conflict=record_key",
                    rows[i : i + 200],  # type: ignore[arg-type]
                    {"Prefer": "resolution=merge-duplicates,return=minimal"},
                )
        finally:
            _cache_patch["active"] = False
        _refresh_cached_dates({str(r.get("flight_date") or "") for r in rows})
        return
    data = _read_file()
    for row in rows:
        data["flights"][row["record_key"]] = row
    _write_file(data)


def _delete_keys(keys: List[str]) -> None:
    if not keys:
        return
    if _supabase_usage_enabled():
        key_set = set(keys)
        cached_hits = [r for r in (_list_cache["flights"] or []) if r.get("record_key") in key_set]
        found_keys = {r.get("record_key") for r in cached_hits}
        dates = {str(r.get("flight_date") or "") for r in cached_hits}
        _cache_patch["active"] = True
        try:
            for i in range(0, len(keys), 100):
                values = ",".join('"' + k.replace('"', "") + '"' for k in keys[i : i + 100])
                encoded = urllib.parse.quote(f"in.({values})", safe="")
                _supabase_request("DELETE", f"{_FLIGHTS_PATH}?record_key={encoded}")
        finally:
            _cache_patch["active"] = False
        if _list_cache["flights"] is not None and found_keys != key_set:
            _invalidate_list_cache()  # 캐시에 없던 편을 지웠으면 날짜를 모르므로 통째로 비운다
        else:
            _refresh_cached_dates(dates)
        return
    data = _read_file()
    for key in keys:
        data["flights"].pop(key, None)
    _write_file(data)


def _save_monthly_flights(raw_records: List[Dict[str, Any]], replace_dates: bool = True, source: str = "manual") -> Dict[str, Any]:
    """월간 SKD 저장. replace_dates 이면 올린 일자의 기존 편 중 이번 목록에 없는 편은 지운다(SKD 재업로드 반영).
    같은 운항이 이미 있으면 담당 지정과 API 최신값은 유지한다."""
    start, end, _ = _retention_window()
    normalized: Dict[str, Dict[str, Any]] = {}
    invalid = 0
    outside = 0
    for raw in raw_records:
        rec = _normalize_record({**raw, "source": raw.get("source") or source})
        if rec is None:
            invalid += 1
            continue
        if not (start <= rec["flight_date"] <= end):
            outside += 1
            continue
        normalized[rec["record_key"]] = rec

    dates = sorted({r["flight_date"] for r in normalized.values()})
    existing = {r["record_key"]: r for r in _list_flights(dates[0], dates[-1])} if dates else {}

    rows: List[Dict[str, Any]] = []
    for key, rec in normalized.items():
        old = existing.get(key) or {}
        merged = dict(rec)
        for field in ("api_time", "api_sched_time", "api_remark", "api_gate", "api_updated_at"):
            if not merged.get(field) and old.get(field):
                merged[field] = old[field]
        if not merged.get("assignee_slot"):
            merged["assignee_slot"] = old.get("assignee_slot", "")
        merged["shift_override"] = old.get("shift_override", "")
        if not merged.get("registration_no"):
            merged["registration_no"] = old.get("registration_no", "")
        rows.append(merged)

    removed: List[str] = []
    if replace_dates and dates:
        date_set = set(dates)
        removed = [k for k, r in existing.items() if r.get("flight_date") in date_set and k not in normalized]

    _upsert_rows(rows)
    _delete_keys(removed)
    _purge_outside_window()
    return {
        "saved": len(rows),
        "removed": len(removed),
        "invalid": invalid,
        "outsideWindow": outside,
        "dates": dates,
        "registrations": [
            {
                "date": r["flight_date"],
                "flight": r["flight"],
                "departureCode": r["departure_code"],
                "arrivalCode": r["arrival_code"],
                "registrationNo": r["registration_no"],
                "updatedAt": r["updated_at"],
            }
            for r in rows
            if r.get("registration_no")
        ],
    }


def _delete_monthly_flight(record_key: str, move_to: str = "") -> None:
    """편 삭제. move_to 가 있으면(시간이 바뀐 편을 API 행으로 정리) 직접 지정한 담당(A/B/C)을 그 행으로 옮긴다.
    조 지정은 옮기지 않는다(시간이 바뀌면 조도 달라지므로)."""
    if move_to:
        flight_date = record_key.split("|")[0]
        target_date = move_to.split("|")[0]
        rows = {r.get("record_key"): r for r in _list_flights(min(flight_date, target_date), max(flight_date, target_date))}
        source, target = rows.get(record_key), rows.get(move_to)
        if source and target and source.get("assignee_slot") and not target.get("assignee_slot"):
            _upsert_rows([{**target, "assignee_slot": source["assignee_slot"], "updated_at": _ts()}])
    _delete_keys([record_key])


def _fill_route(dep: str, arr: str) -> Tuple[str, str]:
    """KJ 편은 인천(ICN) 출발 또는 도착이므로 한쪽만 있으면 다른 쪽은 ICN."""
    if dep and dep != "ICN" and not arr:
        arr = "ICN"
    elif arr and arr != "ICN" and not dep:
        dep = "ICN"
    return dep, arr


def _apply_afocs_times(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """등록번호/AFOCS 엑셀의 일자 + ETD/ETA(변경 시각)를 월간 SKD 에 반영한다(마지막에 올린 것이 이긴다).

    - 편명 + 일자가 같은 월간 SKD 행이 있으면 그 행의 skd_time 만 바꾼다. 경로(DEP/ARR)는 비교하지 않으므로
      엑셀에는 다음 구간(LAX), 월간 SKD 에는 최종 구간(SFO)이 있어도 한 행으로 본다. 담당·조 지정·등록기호는 그대로 둔다.
    - 월간 SKD 에 없는 편은 새 편(source=afocs-excel)으로 추가한다. 잘못 들어온 편은 사람이 확인해 삭제한다.
    - 같은 편명이 하루에 여러 번이면 출발/도착 방향이 같고 시각이 가까운 행에 붙인다."""
    start, end, _ = _retention_window()
    skipped = outside = 0
    wanted: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for item in items:
        flight = _norm_flight(item.get("flight"))
        day = str(item.get("date") or "").strip()[:10]
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(item.get("time") or "").strip())
        if not re.fullmatch(r"KJ\d{2,4}", flight) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            skipped += 1
            continue
        if not (start <= day <= end):
            outside += 1
            continue
        skd = f"{day} {int(m.group(1)):02d}:{m.group(2)}"
        dep, arr = _fill_route(_norm_code(item.get("departureCode")), _norm_code(item.get("arrivalCode")))
        wanted[(flight, day, skd)] = {
            "flight": flight, "flightDate": day, "skdTime": skd, "departureCode": dep, "arrivalCode": arr,
            "registrationNo": _norm_hl(item.get("registrationNo")),
        }
    if not wanted:
        return {"updated": 0, "added": 0, "unchanged": 0, "skipped": skipped, "outsideWindow": outside}

    days = sorted({k[1] for k in wanted})
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for r in _list_flights(days[0], days[-1]):
        if not _is_api_only(r):  # SKD 미입력(API 에만 있는) 행은 대상이 아님 — 엑셀 값으로 새 SKD 편이 된다
            groups.setdefault((r["flight"], r["flight_date"]), []).append(r)

    updates: List[Dict[str, Any]] = []
    added: List[Dict[str, Any]] = []
    unchanged = 0
    used: set = set()
    for (flight, day, skd), item in sorted(wanted.items(), key=lambda kv: kv[0][2]):
        cands = [r for r in groups.get((flight, day), []) if r["record_key"] not in used]
        if not cands:
            added.append(item)
            continue
        item_dir = _direction({"departure_code": item["departureCode"], "arrival_code": item["arrivalCode"]})
        new_time = _parse_minute(skd)

        def rank(r: Dict[str, Any]) -> Tuple[int, float]:
            row_dir = _direction(r)
            old = _parse_minute(r.get("skd_time", ""))
            gap = abs((old - new_time).total_seconds()) if old and new_time else 0.0
            return (0 if not item_dir or not row_dir or item_dir == row_dir else 1, gap)

        best = min(cands, key=rank)
        used.add(best["record_key"])
        if best.get("skd_time") == skd:
            unchanged += 1
        else:
            updates.append({**best, "skd_time": skd, "updated_at": _ts()})

    _upsert_rows(updates)
    saved = 0
    if added:
        saved = _save_monthly_flights(added, replace_dates=False, source="afocs-excel")["saved"]
    return {"updated": len(updates), "added": saved, "unchanged": unchanged, "skipped": skipped, "outsideWindow": outside}


def _set_assignee_slot(record_key: str, slot: str) -> Optional[Dict[str, Any]]:
    slot = str(slot or "").strip().upper()[:1]
    if slot and slot not in SLOTS:
        raise ValueError("담당은 A, B, C 중 하나여야 합니다.")
    flight_date = record_key.split("|")[0]
    for row in _list_flights(flight_date, flight_date):
        if row.get("record_key") == record_key:
            updated = {**row, "assignee_slot": slot, "updated_at": _ts()}
            _upsert_rows([updated])
            return updated
    return None


def _set_shift_override(record_key: str, value: str) -> Optional[Dict[str, Any]]:
    """편별 조 지정. value 는 '' (시간 기준 자동) 또는 'YYYY-MM-DD|A/C/S'(그 업무일자의 그 조에만 표시)."""
    value = str(value or "").strip()
    if len(value) == 12 and value[10] == "|":
        value = value[:11] + value[11].upper()
    if value and not _SHIFT_OVERRIDE_RE.match(value):
        raise ValueError("조 지정 형식이 올바르지 않습니다(예: 2026-11-11|A).")
    flight_date = record_key.split("|")[0]
    for row in _list_flights(flight_date, flight_date):
        if row.get("record_key") == record_key:
            if _supabase_usage_enabled() and not _SHIFT_COLUMN:
                raise RuntimeError("조 지정 열이 없습니다. supabase/monthly_schedule_shift_override.sql 을 실행해 주세요.")
            updated = {**row, "shift_override": value, "updated_at": _ts()}
            _upsert_rows([updated])
            return updated
    return None


# ── 담당 A/B/C 이름 ─────────────────────────────────────────────────────
def _list_assignees(start: Optional[str] = None, end: Optional[str] = None) -> List[Dict[str, Any]]:
    w_start, w_end, _ = _retention_window()
    start = max(start or w_start, w_start)
    end = min(end or w_end, w_end)
    if _supabase_usage_enabled():
        rows = _supabase_request("GET", f"{_ASSIGNEES_PATH}?flight_date=gte.{start}&flight_date=lte.{end}&select=*")
        if not isinstance(rows, list):
            raise RuntimeError("담당자 저장소 응답 형식이 올바르지 않습니다.")
        return [r for r in rows if isinstance(r, dict)]
    return [v for v in _read_file()["assignees"].values() if start <= v.get("flight_date", "") <= end]


def _save_assignees(flight_date: str, shift: str, name_a: str, name_b: str, name_c: str, slot_count: int = 2) -> Dict[str, Any]:
    shift = str(shift or "").strip().upper()
    if shift not in SHIFTS:
        raise ValueError("근무조는 A, C, S 중 하나여야 합니다.")
    flight_date = str(flight_date or "").strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", flight_date):
        raise ValueError("일자 형식이 올바르지 않습니다.")
    row = {
        "assignee_key": f"{flight_date}|{shift}",
        "flight_date": flight_date,
        "shift": shift,
        "name_a": str(name_a or "").strip()[:20],
        "name_b": str(name_b or "").strip()[:20],
        "name_c": str(name_c or "").strip()[:20],
        "slot_count": 3 if slot_count == 3 else 2,
        "updated_at": _ts(),
    }
    if _supabase_usage_enabled():
        def _post(payload: Dict[str, Any]) -> None:
            _supabase_request(
                "POST",
                f"{_ASSIGNEES_PATH}?on_conflict=assignee_key",
                payload,
                {"Prefer": "resolution=merge-duplicates,return=minimal"},
            )

        try:
            _post(row)
        except Exception:
            # slot_count 열을 아직 만들지 않은 경우(SQL 미실행): 이름만 저장한다
            _post({k: v for k, v in row.items() if k != "slot_count"})
    else:
        data = _read_file()
        data["assignees"][row["assignee_key"]] = row
        _write_file(data)
    return row


def _assignee_to_client(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "flightDate": row.get("flight_date", ""),
        "shift": row.get("shift", ""),
        "nameA": row.get("name_a", ""),
        "nameB": row.get("name_b", ""),
        "nameC": row.get("name_c", ""),
        "slotCount": 3 if int(row.get("slot_count") or 2) == 3 else 2,
    }


# ── 인천 API 최신값 반영 ────────────────────────────────────────────────
def _api_row_time(row: Dict[str, Any]) -> str:
    return _norm_datetime(row.get("formattedEstimatedTime") or row.get("estimatedDateTime") or row.get("formattedScheduleTime") or row.get("scheduleDateTime"))


def _api_row_schedule(row: Dict[str, Any]) -> str:
    return _norm_datetime(row.get("formattedScheduleTime") or row.get("scheduleDateTime"))


def _match_api_row(rec: Dict[str, Any], candidates: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """같은 편명·노선(있으면) 중 SKD 시각과 가장 가까운 API 행."""
    same = [c for c in candidates if _norm_flight(c.get("flightNo") or c.get("flightId")) == rec["flight"]]
    if rec.get("departure_code") or rec.get("arrival_code"):
        routed = [
            c for c in same
            if (not rec.get("departure_code") or _norm_code(c.get("departureCode")) == rec["departure_code"])
            and (not rec.get("arrival_code") or _norm_code(c.get("arrivalCode")) == rec["arrival_code"])
        ]
        same = routed or same
    if not same:
        return None
    base = rec.get("skd_time") or rec.get("api_sched_time") or ""
    try:
        skd = datetime.strptime(base, "%Y-%m-%d %H:%M")
    except ValueError:
        return None

    def distance(c: Dict[str, Any]) -> float:
        value = _api_row_schedule(c) or _api_row_time(c)
        try:
            return abs((datetime.strptime(value, "%Y-%m-%d %H:%M") - skd).total_seconds())
        except ValueError:
            return float("inf")

    best = min(same, key=distance)
    return best if distance(best) <= 12 * 3600 else None


def _is_api_only(rec: Dict[str, Any]) -> bool:
    """월간 SKD 에는 없고 인천 API 에서만 가져온 편(SKD 미입력)."""
    return rec.get("source") == "api" and not rec.get("skd_time")


def _rec_base_time(rec: Dict[str, Any]) -> Optional[datetime]:
    try:
        return datetime.strptime(rec.get("skd_time") or rec.get("api_sched_time") or "", "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def _covered_by(flight: str, when: Optional[datetime], recs: List[Dict[str, Any]]) -> bool:
    """같은 편명이 12시간 안에 이미 있는지."""
    if when is None:
        return False
    for rec in recs:
        base = _rec_base_time(rec)
        if rec.get("flight") == flight and base is not None and abs((base - when).total_seconds()) <= 12 * 3600:
            return True
    return False


def _api_only_record(row: Dict[str, Any], now_iso: str) -> Optional[Dict[str, Any]]:
    flight = _norm_flight(row.get("flightNo") or row.get("flightId"))
    sched = _api_row_schedule(row) or _api_row_time(row)
    if not re.fullmatch(r"KJ\d{2,4}", flight) or not sched:
        return None
    dep = _norm_code(row.get("departureCode"))
    arr = _norm_code(row.get("arrivalCode"))
    if dep and dep != "ICN" and not arr:
        arr = "ICN"
    elif arr and arr != "ICN" and not dep:
        dep = "ICN"
    gate = str(row.get("gatenumber") or "").strip()
    flight_date = sched[:10]
    return {
        "record_key": _record_key(flight_date, flight, dep, arr),
        "flight_date": flight_date,
        "flight": flight,
        "departure_code": dep,
        "arrival_code": arr,
        "skd_time": "",
        "registration_no": "",
        "assignee_slot": "",
        "api_time": _api_row_time(row),
        "api_sched_time": _api_row_schedule(row),
        "api_remark": str(row.get("remark") or "").strip(),
        "api_gate": "" if gate in ("-", "") else gate,
        "api_updated_at": now_iso,
        "source": "api",
        "updated_at": now_iso,
    }


async def _refresh_monthly_api(fetch_all_kj=None, today: Optional[date] = None) -> Dict[str, Any]:
    """오늘 ~ 3일 뒤 편의 변경시각·상태·게이트를 인천 API 로 갱신한다.
    월간 SKD 에 없고 인천 API 에만 있는 편은 'SKD 미입력' 편(source=api)으로 추가한다."""
    if fetch_all_kj is None:
        from app.services.incheon_api import get_all_kj_flight_data as fetch_all_kj  # 늦은 import(순환 방지)
    started = _now_kst()
    today = today or started.date()
    days = [(today + timedelta(days=i)).isoformat() for i in range(API_REFRESH_DAYS_AHEAD + 1)]
    stored = _list_flights(days[0], days[-1])

    api_rows: List[Dict[str, Any]] = []
    fetched_any = False
    ok_days: List[str] = []
    for day in days:
        try:
            api_rows.extend(await fetch_all_kj(start_date=day, end_date=day))
            fetched_any = True
            ok_days.append(day)
        except Exception:
            continue
    if not stored and not api_rows:
        return {"checked": 0, "updated": 0, "added": 0, "days": days}

    now_iso = _ts()
    real = [r for r in stored if not _is_api_only(r)]

    # 월간 SKD 로 올린 편이 이제 같은 편을 덮으면 SKD 미입력 편은 지운다
    stale_api_only = [r["record_key"] for r in stored if _is_api_only(r) and _covered_by(r["flight"], _rec_base_time(r), real)]
    stale_set = set(stale_api_only)
    stored = [r for r in stored if r["record_key"] not in stale_set]

    changed: List[Dict[str, Any]] = []
    replaced_keys: List[str] = []
    for rec in stored:
        match = _match_api_row(rec, api_rows)
        if not match:
            continue
        # SKD 에 출발지/도착지가 비어 있으면(예: 인천 출발편의 도착 공항) 인천 API 의 공항 코드로 채운다.
        # 운항 키에 노선이 들어 있으므로 새 키로 옮기고 기존 키는 지운다.
        fill_dep = rec.get("departure_code") or _norm_code(match.get("departureCode"))
        fill_arr = rec.get("arrival_code") or _norm_code(match.get("arrivalCode"))
        if (fill_dep, fill_arr) != (rec.get("departure_code", ""), rec.get("arrival_code", "")):
            new_key = _record_key(rec["flight_date"], rec["flight"], fill_dep, fill_arr)
            replaced_keys.append(rec["record_key"])
            rec = {**rec, "departure_code": fill_dep, "arrival_code": fill_arr, "record_key": new_key}
        gate = str(match.get("gatenumber") or "").strip()
        new_values = {
            "api_time": _api_row_time(match),
            "api_sched_time": _api_row_schedule(match),
            "api_remark": str(match.get("remark") or "").strip(),
            "api_gate": "" if gate in ("-", "") else gate,
        }
        if any(rec.get(k, "") != v for k, v in new_values.items()) or not rec.get("api_updated_at"):
            changed.append({**rec, **new_values, "api_updated_at": now_iso})
        else:
            changed.append({**rec, "api_updated_at": now_iso})

    # 월간 SKD 에 없는 인천 API 편 추가 (오늘 ~ 3일 뒤)
    added: List[Dict[str, Any]] = []
    seen_keys = {r["record_key"] for r in stored}
    for row in api_rows:
        rec = _api_only_record(row, now_iso)
        if rec is None or rec["flight_date"] not in days or rec["record_key"] in seen_keys:
            continue
        if _covered_by(rec["flight"], _rec_base_time(rec), stored):
            continue
        seen_keys.add(rec["record_key"])
        stored.append(rec)  # 같은 API 편이 두 번 들어와도 한 번만 추가
        added.append(rec)

    _upsert_rows(changed + added)
    new_keys = {r["record_key"] for r in changed + added}
    _delete_keys([k for k in replaced_keys if k not in new_keys] + stale_api_only)
    result = {"checked": len(stored), "updated": len(changed), "added": len(added), "days": days, "apiRows": len(api_rows)}
    if fetched_any:
        # started/okDays: 'API 와 짝을 못 찾은 SKD 행' 경고(_api_checks)의 기준. 조회에 성공한 일자만 판단한다.
        _last_api_refresh.update({"at": _now_kst(), "started": started, "okDays": ok_days, "result": result})
    return result


# ── SKD 와 API 가 맞지 않는 편 점검 ─────────────────────────────────────
def _to_kst_naive(value: Any) -> Optional[datetime]:
    """ISO 문자열/시각 → 한국 시각 naive datetime. 시간대가 없으면 한국 시각으로 본다."""
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = (dt.astimezone(timezone.utc) + timedelta(hours=9)).replace(tzinfo=None)
    return dt


def _parse_minute(value: str) -> Optional[datetime]:
    try:
        return datetime.strptime(value or "", "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def _direction(rec: Dict[str, Any]) -> str:
    if rec.get("departure_code") == "ICN":
        return "dep"
    if rec.get("arrival_code") == "ICN":
        return "arr"
    return ""


def _api_checks(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """마지막 인천 API 갱신에서 짝을 찾지 못한 월간 SKD 행을 점검한다(오늘~3일 뒤, 조회에 성공한 일자만).

    - 같은 편명의 'SKD 미입력'(API 에만 있는) 행이 하루 안팎에 있으면 시간이 크게 바뀐 편으로 보고 서로 연결한다(moved / moved-from).
      1차 짝찾기가 12시간까지만 보므로, 그보다 크게 바뀐 편(예: 01:10 → 16:20)을 여기서 잡는다.
    - 연결할 API 행도 없으면 'API 에 없음'(missing: 결항·삭제·입력 오류 확인).
    자동으로 합치거나 지우지 않는다. 사람이 확인하고 삭제한다."""
    started = _last_api_refresh.get("started")
    ok_days = set(_last_api_refresh.get("okDays") or [])
    if started is None or not ok_days:
        return {}
    started = started.replace(microsecond=0)  # 저장된 시각(api_updated_at)이 초 단위라 같은 단위로 비교

    pending: List[Dict[str, Any]] = []
    api_only: List[Dict[str, Any]] = []
    for r in rows:
        if _is_api_only(r):
            applied = _to_kst_naive(r.get("api_updated_at"))
            if applied is not None and applied >= started:  # 이번 갱신에서도 API 가 돌려준 행만
                api_only.append(r)
            continue
        if r.get("flight_date") not in ok_days:
            continue
        applied = _to_kst_naive(r.get("api_updated_at"))
        if applied is not None and applied >= started:
            continue  # 이번 갱신에서 API 와 짝을 찾음
        updated = _to_kst_naive(r.get("updated_at"))
        if updated is not None and updated > started:
            continue  # 마지막 갱신 뒤에 올린/수정한 행은 아직 확인 전
        pending.append(r)

    pairs: List[Tuple[float, Dict[str, Any], Dict[str, Any]]] = []
    for s in pending:
        s_time = _parse_minute(s.get("skd_time", ""))
        if s_time is None:
            continue
        for a in api_only:
            if a.get("flight") != s.get("flight"):
                continue
            a_time = _parse_minute(a.get("api_sched_time") or a.get("api_time") or "")
            if a_time is None or abs((a_time.date() - s_time.date()).days) > 1:
                continue
            ds, da = _direction(s), _direction(a)
            if ds and da and ds != da:
                continue
            pairs.append((abs((a_time - s_time).total_seconds()), s, a))
    pairs.sort(key=lambda p: p[0])

    checks: Dict[str, Dict[str, Any]] = {}
    used_api: set = set()
    for gap, s, a in pairs:
        if s["record_key"] in checks or a["record_key"] in used_api:
            continue
        used_api.add(a["record_key"])
        minutes = int(gap // 60)
        api_time = a.get("api_time") or a.get("api_sched_time") or ""
        checks[s["record_key"]] = {"kind": "moved", "apiTime": api_time, "apiRecordKey": a["record_key"], "gapMinutes": minutes}
        checks[a["record_key"]] = {"kind": "moved-from", "skdTime": s.get("skd_time", ""), "skdRecordKey": s["record_key"], "gapMinutes": minutes}
    for s in pending:
        if s["record_key"] not in checks:
            checks[s["record_key"]] = {"kind": "missing"}
    return checks


async def _maybe_refresh_monthly_api(min_interval_minutes: int = 10, fetch_all_kj=None) -> Optional[Dict[str, Any]]:
    """마지막 갱신 후 min_interval_minutes 가 지났을 때만 갱신(인천 API 호출 절약)."""
    last = _last_api_refresh.get("at")
    if last is not None and (_now_kst() - last) < timedelta(minutes=min_interval_minutes):
        return None
    return await _refresh_monthly_api(fetch_all_kj=fetch_all_kj)


def _last_api_refresh_iso() -> str:
    last = _last_api_refresh.get("at")
    return last.isoformat(timespec="seconds") if last else ""
