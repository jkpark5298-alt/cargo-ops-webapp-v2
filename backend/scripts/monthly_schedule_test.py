"""Monthly Scheduled Flight 테스트 (임시 파일 저장소·가짜 인천 API — 운영 영향 없음)

사용법 (backend 폴더에서): python scripts/monthly_schedule_test.py
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import date, timedelta

tmp = tempfile.mkdtemp(prefix="monthly-test-")
for env, name in [
    ("LATEST_SCHEDULE_FILE", "latest.json"), ("SCHEDULE_SLOTS_FILE", "slots.json"), ("PUSH_SUBSCRIPTIONS_FILE", "push.json"),
    ("AUTO_PUSH_STATUS_FILE", "auto.json"), ("NOTIFICATION_HISTORY_FILE", "history.json"),
    ("INCHEON_API_USAGE_FILE", "usage.json"), ("AIRCRAFT_REGISTRATION_FILE", "reg.json"),
    ("MONTHLY_SCHEDULE_FILE", "monthly.json"),
]:
    os.environ[env] = os.path.join(tmp, name)
for env in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SERVICE_KEY", "API_ACCESS_TOKEN"):
    os.environ.pop(env, None)
os.environ["AUTO_PUSH_ENABLED"] = "false"
os.environ["INCHEON_API_SERVICE_KEY"] = "dummy"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.getcwd())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services import monthly_schedule as ms  # noqa: E402
from app.services.aircraft_registration import _read_aircraft_registrations  # noqa: E402
from app.services.flight_common import _now_kst  # noqa: E402

client = TestClient(app)
passed = 0


def check(name, cond, detail=""):
    global passed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        print("FAIL", name, detail)
        sys.exit(1)


# 기간·제목
check("제목: 'Monthly Scheduled Flight('26.11.1~11.30)'", ms._monthly_title(date(2026, 11, 5)) == "Monthly Scheduled Flight('26.11.1~11.30)", ms._monthly_title(date(2026, 11, 5)))
check("보관: 11월 → 11/01 ~ 12/02", ms._retention_window(date(2026, 11, 5))[:2] == ("2026-11-01", "2026-12-02"))
check("보관: 12월 → 12/01 ~ 다음 해 1/02", ms._retention_window(date(2026, 12, 31))[:2] == ("2026-12-01", "2027-01-02"))
check("보관: 윤년 2월 말일 29일", ms._retention_window(date(2028, 2, 10))[2] == "2028-02-29")
check("ETD/ETA 형식 정규화", [ms._norm_datetime(v) for v in ("2026-11-06 23:15", "2026/11/6 0:45", "202611062315", "2026.11.06 09:00")]
      == ["2026-11-06 23:15", "2026-11-06 00:45", "2026-11-06 23:15", "2026-11-06 09:00"])
check("편명 정규화 KJ0795 → KJ795", ms._norm_flight("KJ0795") == "KJ795" and ms._norm_flight("kj-283") == "KJ283")

today = _now_kst().date()
d0 = today.isoformat()
d1 = (today + timedelta(days=1)).isoformat()
prev_month_day = (today.replace(day=1) - timedelta(days=3)).isoformat()


def rec(flight, when, dep, arr, hl=""):
    return {"flight": flight, "skdTime": when, "departureCode": dep, "arrivalCode": arr, "registrationNo": hl}


# 1) 저장(월간 SKD 업로드)
res = client.post("/flights/monthly-schedule", json={"source": "excel", "records": [
    rec("KJ0795", f"{d0} 23:15", "ICN", "FRA", "HL7423"),
    rec("KJ967", f"{d0} 23:00", "ICN", "HKG", "7620"),
    rec("KJ911", f"{d1} 00:45", "ORD", "ICN", "HL7417"),
    rec("KJ248", f"{d0} 07:10", "ICN", "ATL"),
    rec("OZ0790", f"{d0} 09:00", "MXP", "ICN", "HL7419"),          # KJ 아님 → 제외
    rec("KJ1", "잘못된 시각", "ICN", "NRT"),                         # 시각 없음 → 제외
    rec("KJ22", f"{prev_month_day} 10:00", "ICN", "NRT"),           # 보관 기간 밖 → 제외
]}).json()
check("KJ 편 4건 저장, 잘못된 2건·기간 밖 1건 제외", res["saved"] == 4 and res["invalid"] == 2 and res["outsideWindow"] == 1, res)
check("등록기호 3건이 기존 등록기록에도 저장(③·초기화면에서 사용)", res["registrationSaved"] == 3, res)
regs = {(r["date"], r["flight"]): r["registrationNo"] for r in _read_aircraft_registrations()}
check("등록기록: KJ795 HL7423, 숫자만 넣은 7620 → HL7620", regs.get((d0, "KJ795")) == "HL7423" and regs.get((d0, "KJ967")) == "HL7620", regs)

data = client.get("/flights/monthly-schedule").json()
flights = {f["flight"]: f for f in data["flights"]}
check("조회: 4편, 일자·노선·시각 유지", set(flights) == {"KJ795", "KJ967", "KJ911", "KJ248"} and flights["KJ911"]["flightDate"] == d1 and flights["KJ911"]["skdTime"] == f"{d1} 00:45", data["flights"])
check("조회: 제목·보관 기간 포함", data["title"].startswith("Monthly Scheduled Flight('") and data["window"]["start"].endswith("-01"))

# 2) 담당 지정·이름
key967 = flights["KJ967"]["recordKey"]
res = client.post("/flights/monthly-schedule/assignee-slot", json={"recordKey": key967, "slot": "b"}).json()
check("편별 담당 B 지정", res["flight"]["assigneeSlot"] == "B", res)
check("담당은 A/B/C만", client.post("/flights/monthly-schedule/assignee-slot", json={"recordKey": key967, "slot": "D"}).status_code == 400)
res = client.post("/flights/monthly-schedule/assignees", json={"flightDate": d0, "shift": "C", "nameA": "홍길동", "nameB": "", "nameC": "김철수"}).json()
check("근무조별 담당 이름 저장(기본 2칸 A·B)", res["assignee"]["nameA"] == "홍길동" and res["assignee"]["shift"] == "C" and res["assignee"]["slotCount"] == 2, res)
res = client.post("/flights/monthly-schedule/assignees", json={"flightDate": d0, "shift": "A", "nameA": "박종규", "slotCount": 3}).json()
check("3칸(A·B·C) 선택 저장", res["assignee"]["slotCount"] == 3, res)
res = client.post("/flights/monthly-schedule/assignees", json={"flightDate": d0, "shift": "S", "nameA": "x", "slotCount": 7}).json()
check("잘못된 값은 기본 2칸으로", res["assignee"]["slotCount"] == 2, res)
got = {(a["flightDate"], a["shift"]): a for a in client.get("/flights/monthly-schedule").json()["assignees"]}
check("조회에서 근무조별 칸 수 유지", got[(d0, "A")]["slotCount"] == 3 and got[(d0, "C")]["slotCount"] == 2, got)

# 도착지(또는 출발지)가 비어 있으면 ICN 으로 채움
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ932", f"{d0} 14:20", "CAN", ""), rec("KJ587", f"{d0} 16:15", "", "BRU")]})
infer = {f["flight"]: (f["departureCode"], f["arrivalCode"]) for f in client.get("/flights/monthly-schedule").json()["flights"]}
check("ARR 빈칸 → ICN, DEP 빈칸 → ICN", infer["KJ932"] == ("CAN", "ICN") and infer["KJ587"] == ("ICN", "BRU"), infer)
client.delete("/flights/monthly-schedule/" + f"{d0}|KJ932|CAN|ICN")
client.delete("/flights/monthly-schedule/" + f"{d0}|KJ587|ICN|BRU")
check("근무조는 A/C/S만", client.post("/flights/monthly-schedule/assignees", json={"flightDate": d0, "shift": "B"}).status_code == 400)

# 3) 같은 일자 SKD 재업로드: 빠진 편 삭제, 담당 지정은 유지
res = client.post("/flights/monthly-schedule", json={"records": [
    rec("KJ967", f"{d0} 23:00", "ICN", "HKG"),
    rec("KJ795", f"{d0} 23:20", "ICN", "FRA", "HL7423"),
]}).json()
data = client.get("/flights/monthly-schedule").json()
flights = {f["flight"]: f for f in data["flights"]}
check("재업로드: 그 일자에 없는 KJ248 삭제, 다른 일자 KJ911 유지", "KJ248" not in flights and "KJ911" in flights, list(flights))
check("재업로드: 담당 지정·등록기호 유지, 시각 갱신", flights["KJ967"]["assigneeSlot"] == "B" and flights["KJ967"]["registrationNo"] == "HL7620" and flights["KJ795"]["skdTime"].endswith("23:20"), flights)

# 4) 한 줄 수정(replaceDates=False)은 다른 편을 지우지 않음
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ100", f"{d0} 12:00", "ICN", "NRT")]})
check("한 줄 추가는 같은 일자 다른 편 유지", {"KJ100", "KJ967", "KJ795"} <= {f["flight"] for f in client.get("/flights/monthly-schedule").json()["flights"]})

# 5) 삭제
key100 = next(f["recordKey"] for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ100")
client.delete(f"/flights/monthly-schedule/{key100}")
check("편 삭제", "KJ100" not in {f["flight"] for f in client.get("/flights/monthly-schedule").json()["flights"]})

# 6) 보관 기간 밖 기록은 조회 때 자동 삭제
raw = json.loads(open(os.environ["MONTHLY_SCHEDULE_FILE"], encoding="utf-8").read())
raw["flights"]["old"] = {"record_key": "old", "flight_date": prev_month_day, "flight": "KJ9", "skd_time": f"{prev_month_day} 10:00"}
open(os.environ["MONTHLY_SCHEDULE_FILE"], "w", encoding="utf-8").write(json.dumps(raw, ensure_ascii=False))
client.get("/flights/monthly-schedule")
check("지난달 기록 자동 삭제", "old" not in json.loads(open(os.environ["MONTHLY_SCHEDULE_FILE"], encoding="utf-8").read())["flights"])

# 7) 인천 API 최신값 반영(가짜 API)
api_calls = []


async def fake_all_kj(start_date, end_date):
    api_calls.append(start_date)
    if start_date == d0:
        return [
            {"flightNo": "KJ967", "departureCode": "ICN", "arrivalCode": "HKG", "formattedScheduleTime": f"{d0.replace('-', '/')} 23:00",
             "formattedEstimatedTime": f"{d0.replace('-', '/')} 23:40", "remark": "지연", "gatenumber": "623"},
            {"flightNo": "KJ795", "departureCode": "ICN", "arrivalCode": "FRA", "formattedScheduleTime": f"{d0.replace('-', '/')} 23:20",
             "formattedEstimatedTime": f"{d0.replace('-', '/')} 23:20", "remark": "", "gatenumber": "-"},
        ]
    return []


result = asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj))
check("API 갱신: 오늘~3일 뒤(4일) 조회", len(api_calls) == 4 and api_calls[0] == d0, api_calls)
flights = {f["flight"]: f for f in client.get("/flights/monthly-schedule").json()["flights"]}
check("API 변경시각·상태·게이트 반영", flights["KJ967"]["apiTime"] == f"{d0} 23:40" and flights["KJ967"]["apiRemark"] == "지연" and flights["KJ967"]["apiGate"] == "623", flights["KJ967"])
check("API 예정시각도 저장(API 변경 표시용)", flights["KJ967"]["apiSchedTime"] == f"{d0} 23:00" and flights["KJ795"]["apiSchedTime"] == f"{d0} 23:20", flights["KJ967"])
check("게이트 '-'는 빈칸, SKD 시각은 그대로", flights["KJ795"]["apiGate"] == "" and flights["KJ795"]["skdTime"].endswith("23:20"), flights["KJ795"])
check("API 에 없는 편은 API 값 없음", flights["KJ911"]["apiTime"] == "", flights["KJ911"])

# 도착지가 빈 인천 출발편: 인천 API 공항 코드로 채우고 중복 없이 키를 옮김
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ587", f"{d0} 16:15", "ICN", "")]})
before = [f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ587"]
check("준비: ICN 출발 KJ587 의 도착지가 비어 있음", len(before) == 1 and before[0]["arrivalCode"] == "", before)


async def fake_all_kj_with_587(start_date, end_date):
    rows = await fake_all_kj(start_date, end_date)
    if start_date == d0:
        rows.append({"flightNo": "KJ587", "departureCode": "ICN", "arrivalCode": "BRU", "formattedScheduleTime": f"{d0.replace('-', '/')} 16:15",
                     "formattedEstimatedTime": f"{d0.replace('-', '/')} 17:00", "remark": "지연", "gatenumber": "621"})
    return rows


ms._last_api_refresh["at"] = None
asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_with_587))
after = [f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ587"]
check("API 로 ICN 출발편 도착지(BRU) 채움, 편은 1건만(중복 없음)", len(after) == 1 and after[0]["arrivalCode"] == "BRU" and after[0]["apiTime"].endswith("17:00") and after[0]["recordKey"].endswith("|ICN|BRU"), after)

api_calls.clear()
asyncio.run(ms._maybe_refresh_monthly_api(10, fetch_all_kj=fake_all_kj))
check("10분 안 재요청은 인천 API 호출 생략", api_calls == [], api_calls)

# 7-2) 화면 새로고침: 일반 열기는 3분 간격 생략, 새로고침 버튼(force)은 즉시 인천 API 재조회
import app.services.incheon_api as _incheon  # noqa: E402

api_calls.clear()
_incheon.get_all_kj_flight_data = fake_all_kj
client.get("/flights/monthly-schedule?refresh=true&force=true")
check("force=true: 방금 갱신했어도 인천 API 를 다시 조회", len(api_calls) == 4, api_calls)
api_calls.clear()
client.get("/flights/monthly-schedule?refresh=true")
check("force 없이 열면 3분 안 재요청은 생략", api_calls == [], api_calls)
ms._last_api_refresh["at"] = _now_kst() - timedelta(minutes=4)
client.get("/flights/monthly-schedule?refresh=true")
check("3분이 지나면 일반 열기도 다시 조회", len(api_calls) == 4, api_calls)

# 7-3) 월간 SKD 에 없는 인천 API 편은 'SKD 미입력' 편(source=api)으로 추가
async def fake_all_kj_extra(start_date, end_date):
    rows = await fake_all_kj(start_date, end_date)
    if start_date == d0:
        rows.append({"flightNo": "KJ387", "departureCode": "ICN", "arrivalCode": "HAN", "formattedScheduleTime": f"{d0.replace('-', '/')} 05:30",
                     "formattedEstimatedTime": f"{d0.replace('-', '/')} 05:45", "remark": "", "gatenumber": "625"})
        rows.append({"flightNo": "KJ948", "departureCode": "PVG", "arrivalCode": "ICN", "formattedScheduleTime": f"{d0.replace('-', '/')} 06:25",
                     "formattedEstimatedTime": f"{d0.replace('-', '/')} 06:25", "remark": "", "gatenumber": "673"})
    return rows


ms._last_api_refresh["at"] = None
res_add = asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_extra))
all_f = client.get("/flights/monthly-schedule").json()["flights"]
extra = {f["flight"]: f for f in all_f if f["source"] == "api"}
check("API 에만 있는 편 2건 추가", set(extra) == {"KJ387", "KJ948"} and res_add["added"] == 2, (res_add, list(extra)))
check("추가된 편: SKD 시각 비어 있음, API 시각·게이트 저장", extra["KJ387"]["skdTime"] == "" and extra["KJ387"]["apiTime"] == f"{d0} 05:45" and extra["KJ387"]["apiSchedTime"] == f"{d0} 05:30" and extra["KJ387"]["apiGate"] == "625", extra["KJ387"])
check("추가된 편: 일자·노선 저장", extra["KJ948"]["flightDate"] == d0 and extra["KJ948"]["departureCode"] == "PVG" and extra["KJ948"]["arrivalCode"] == "ICN", extra["KJ948"])
asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_extra))
check("다시 갱신해도 중복 추가 없음", len([f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ387"]) == 1)
check("월간 SKD 에 있는 편(KJ967)은 SKD 미입력으로 추가되지 않음", len([f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ967"]) == 1)

# 월간 SKD 에 KJ387 을 올리면 SKD 미입력 편은 사라지고 SKD 편이 API 값을 받음
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ387", f"{d0} 05:30", "ICN", "HAN")]})
asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_extra))
k387 = [f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ387"]
check("SKD 입력 후 KJ387 은 1건(SKD 있음)이고 API 값 반영", len(k387) == 1 and k387[0]["skdTime"].endswith("05:30") and k387[0]["source"] != "api" and k387[0]["apiTime"].endswith("05:45"), k387)
res_idle = asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_extra))
check("남은 SKD 미입력 편은 KJ948 뿐", [f["flight"] for f in client.get("/flights/monthly-schedule").json()["flights"] if f["source"] == "api"] == ["KJ948"])

# 7-2) ③ 등록번호 / AFOCS 등록 기록으로 빈 등록기호 채우기 (월간에 직접 입력한 값은 유지)
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [
    rec("KJ610", f"{d0} 10:00", "ICN", "NRT"), rec("KJ611", f"{d0} 11:00", "ICN", "KIX", "HL8001")]})
client.post("/flights/aircraft-registrations", json={"mode": "merge", "records": [
    {"date": d0, "flight": "KJ610", "departureCode": "ICN", "arrivalCode": "NRT", "registrationNo": "HL7777", "source": "excel"},
    {"date": d0, "flight": "KJ611", "departureCode": "ICN", "arrivalCode": "KIX", "registrationNo": "HL9999", "source": "excel"},
    {"date": "2026-01-01", "flight": "KJ610", "registrationNo": "HL1111", "source": "excel"}]})
byf = {f["flight"]: f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flightDate"] == d0}
check("월간에 등록기호가 없으면 등록 기록으로 채움", byf["KJ610"]["registrationNo"] == "HL7777", byf["KJ610"])
check("등록 기록(일자+노선 일치)이 있으면 월간 SKD 값보다 우선", byf["KJ611"]["registrationNo"] == "HL9999", byf["KJ611"])
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ612", f"{d0} 12:00", "ICN", "HKG")]})
client.post("/flights/aircraft-registrations", json={"mode": "merge", "records": [
    {"date": "2026-01-01", "flight": "KJ612", "registrationNo": "HL2222", "source": "excel"}]})
byf = {f["flight"]: f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flightDate"] == d0}
check("다른 날짜의 같은 편명 기록은 쓰지 않음", byf["KJ612"]["registrationNo"] == "", byf["KJ612"])

# 7-4) 편별 조 지정
k967 = next(f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ967")
res = client.post("/flights/monthly-schedule/shift", json={"recordKey": k967["recordKey"], "shift": f"{d0}|a"})
check("편별 조 지정 저장(소문자도 허용)", res.status_code == 200 and res.json()["flight"]["shiftOverride"] == f"{d0}|A", res.text)
check("조 지정 형식 오류는 400", client.post("/flights/monthly-schedule/shift", json={"recordKey": k967["recordKey"], "shift": "A"}).status_code == 400)
check("없는 편은 404", client.post("/flights/monthly-schedule/shift", json={"recordKey": "x|y", "shift": ""}).status_code == 404)
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ967", f"{d0} 23:00", "ICN", "HKG")]})
k967 = next(f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ967")
check("월간 SKD 재업로드해도 조 지정은 유지", k967["shiftOverride"] == f"{d0}|A", k967)
asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj))
k967 = next(f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ967")
check("API 갱신 후에도 조 지정 유지", k967["shiftOverride"] == f"{d0}|A", k967)
client.post("/flights/monthly-schedule/shift", json={"recordKey": k967["recordKey"], "shift": ""})
k967 = next(f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] == "KJ967")
check("조 지정 해제(시간 기준으로 복귀)", k967["shiftOverride"] == "", k967)

# 7-5) SKD 와 API 가 맞지 않는 편 점검: 12시간 넘게 바뀐 편(moved), API 에 없는 편(missing)
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [
    rec("KJ957", f"{d1} 01:10", "ICN", "", "HL7419"),      # API 에는 16:20 으로만 있음(15시간 차이)
    rec("KJ958", f"{d1} 03:00", "ICN", "HKG"),              # API 에 없음
    rec("KJ959", f"{d1} 09:00", "ICN", "NRT")]})            # API 에 정상 반영
client.post("/flights/monthly-schedule/assignee-slot", json={"recordKey": f"{d1}|KJ957|ICN|", "slot": "B"})


async def fake_all_kj_moved(start_date, end_date):
    rows = await fake_all_kj(start_date, end_date)
    if start_date == d1:
        rows.append({"flightNo": "KJ957", "departureCode": "ICN", "arrivalCode": "PVG", "formattedScheduleTime": f"{d1.replace('-', '/')} 16:20",
                     "formattedEstimatedTime": f"{d1.replace('-', '/')} 16:20", "remark": "", "gatenumber": "623"})
        rows.append({"flightNo": "KJ959", "departureCode": "ICN", "arrivalCode": "NRT", "formattedScheduleTime": f"{d1.replace('-', '/')} 09:00",
                     "formattedEstimatedTime": f"{d1.replace('-', '/')} 09:00", "remark": "", "gatenumber": "624"})
    return rows


ms._last_api_refresh["at"] = None
asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_moved))
chk = {f["recordKey"]: f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flightDate"] == d1}
k957 = chk[f"{d1}|KJ957|ICN|"]
k957_api = chk[f"{d1}|KJ957|ICN|PVG"]
check("12시간 넘게 바뀐 편: SKD 행에 moved 경고(API 시각·차이 포함)",
      k957.get("apiCheck", {}).get("kind") == "moved" and k957["apiCheck"]["apiTime"] == f"{d1} 16:20" and k957["apiCheck"]["gapMinutes"] == 910
      and k957["apiCheck"]["apiRecordKey"] == f"{d1}|KJ957|ICN|PVG", k957)
check("같은 편의 API 행에는 moved-from 안내", k957_api.get("apiCheck", {}).get("kind") == "moved-from" and k957_api["apiCheck"]["skdRecordKey"] == f"{d1}|KJ957|ICN|", k957_api)
check("API 에 아예 없는 SKD 편은 missing 경고", chk[f"{d1}|KJ958|ICN|HKG"].get("apiCheck") == {"kind": "missing"}, chk[f"{d1}|KJ958|ICN|HKG"])
check("API 와 정상 매칭된 편은 경고 없음", "apiCheck" not in chk[f"{d1}|KJ959|ICN|NRT"], chk[f"{d1}|KJ959|ICN|NRT"])
check("moved 경고는 자동으로 합치거나 지우지 않음(두 행 모두 존재)", f"{d1}|KJ957|ICN|" in chk and f"{d1}|KJ957|ICN|PVG" in chk)

# 조회에 실패한 일자의 편은 판단하지 않는다(API 장애로 인한 오경고 방지)
async def fake_all_kj_d1_down(start_date, end_date):
    if start_date == d1:
        raise RuntimeError("api down")
    return await fake_all_kj_moved(start_date, end_date)


ms._last_api_refresh["at"] = None
asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_d1_down))
chk = {f["recordKey"]: f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flightDate"] == d1}
check("API 조회에 실패한 일자는 경고하지 않음", all("apiCheck" not in f for f in chk.values()), [k for k, f in chk.items() if "apiCheck" in f])
asyncio.run(ms._refresh_monthly_api(fetch_all_kj=fake_all_kj_moved))

# 경고 행 정리(삭제): 직접 지정한 담당은 API 행으로 옮긴다
res = client.delete(f"/flights/monthly-schedule/{d1}|KJ957|ICN|?moveTo={d1}|KJ957|ICN|PVG")
chk = {f["recordKey"]: f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flightDate"] == d1}
check("정리 삭제: SKD 행 삭제 + 담당(B)이 API 행으로 이동", res.status_code == 200 and f"{d1}|KJ957|ICN|" not in chk and chk[f"{d1}|KJ957|ICN|PVG"]["assigneeSlot"] == "B", (res.text, chk.get(f"{d1}|KJ957|ICN|PVG")))
check("정리 후 API 행의 moved-from 안내는 사라짐", "apiCheck" not in chk[f"{d1}|KJ957|ICN|PVG"], chk[f"{d1}|KJ957|ICN|PVG"])

# 7-6) 등록번호/AFOCS 엑셀의 변경 시각을 월간 SKD 보다 우선 반영(편명+일자 기준, 경로 무시, 없는 편은 추가, 마지막 업로드 우선)
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ700", f"{d1} 10:00", "ICN", "SFO", "HL7001")]})
client.post("/flights/monthly-schedule/assignee-slot", json={"recordKey": f"{d1}|KJ700|ICN|SFO", "slot": "B"})
afocs_items = [
    {"flight": "KJ700", "date": d1, "time": "11:30", "departureCode": "ICN", "arrivalCode": "LAX"},   # 월간에는 SFO — 경로 달라도 같은 편
    {"flight": "KJ701", "date": d1, "time": "12:00", "departureCode": "ICN", "arrivalCode": "HKG", "registrationNo": "HL7002"},  # 월간에 없음 → 추가
    {"flight": "KJ702", "date": d1, "time": ""},                                                       # 시각 없음 → 건너뜀
    {"flight": "KJ703", "date": prev_month_day, "time": "09:00"},                                     # 보관 기간 밖
]
res = client.post("/flights/monthly-schedule/afocs-times", json={"items": afocs_items})
body = res.json()
check("엑셀 시각 반영: 수정 1·추가 1·건너뜀 1·기간 밖 1", res.status_code == 200 and (body["updated"], body["added"], body["skipped"], body["outsideWindow"]) == (1, 1, 1, 1), res.text)
byk = {f["recordKey"]: f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flightDate"] == d1}
k700 = byk[f"{d1}|KJ700|ICN|SFO"]
check("월간 SKD 행의 시각만 엑셀 값으로(경로·등록기호·담당 유지, 행 중복 없음)", k700["skdTime"] == f"{d1} 11:30" and k700["arrivalCode"] == "SFO" and k700["registrationNo"] == "HL7001" and k700["assigneeSlot"] == "B"
      and len([k for k in byk if "|KJ700|" in k]) == 1, k700)
k701 = byk[f"{d1}|KJ701|ICN|HKG"]
check("월간 SKD 에 없던 편은 새 편으로 추가(source=afocs-excel)", k701["skdTime"] == f"{d1} 12:00" and k701["source"] == "afocs-excel" and k701["registrationNo"] == "HL7002", k701)
res = client.post("/flights/monthly-schedule/afocs-times", json={"items": afocs_items[:2]})
check("같은 엑셀을 다시 올려도 변동 없음(중복 추가 없음)", res.json()["updated"] == 0 and res.json()["unchanged"] == 2 and len([f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["flight"] in ("KJ700", "KJ701") and f["flightDate"] == d1]) == 2, res.text)
client.post("/flights/monthly-schedule", json={"replaceDates": False, "records": [rec("KJ700", f"{d1} 10:00", "ICN", "SFO", "HL7001")]})
k700 = next(f for f in client.get("/flights/monthly-schedule").json()["flights"] if f["recordKey"] == f"{d1}|KJ700|ICN|SFO")
check("마지막 업로드 우선: 월간 SKD 를 다시 올리면 월간 값(10:00)으로 돌아감", k700["skdTime"] == f"{d1} 10:00", k700)
# 8) 토큰 보호
os.environ["API_ACCESS_TOKEN"] = "t"
check("토큰 설정 시 저장은 토큰 필요", client.post("/flights/monthly-schedule", json={"records": []}).status_code == 401)
check("토큰 설정 시 엑셀 시각 반영도 토큰 필요", client.post("/flights/monthly-schedule/afocs-times", json={"items": []}).status_code == 401)
check("조회는 토큰 없이 가능", client.get("/flights/monthly-schedule").status_code == 200)
os.environ.pop("API_ACCESS_TOKEN", None)

print(f"\n{passed}개 통과")
