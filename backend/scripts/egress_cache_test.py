"""Supabase 전송량 절약 테스트 — 바뀐 경우에만 전체를 읽는지, 압축 응답을 푸는지 확인한다.

1) 등록기호: 5분마다 "개수 + 마지막 수정 시각"만 확인하고, 바뀌었을 때만 전체를 읽는다.
2) 최신 방(latest_schedule_rooms): updated_at만 확인하고, 바뀌었을 때만 방 전체를 읽는다.
3) gzip 응답 풀기.
사용법 (backend 폴더에서): python scripts/egress_cache_test.py
"""
import gzip
import json
import os
import sys
import tempfile
import urllib.parse

sys.path.insert(0, os.getcwd())
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

tmp = tempfile.mkdtemp(prefix="egress-cache-test-")
os.environ["AIRCRAFT_REGISTRATION_FILE"] = os.path.join(tmp, "reg.json")
os.environ["LATEST_SCHEDULE_FILE"] = os.path.join(tmp, "latest.json")
os.environ["SCHEDULE_SLOTS_FILE"] = os.path.join(tmp, "slots.json")
for key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SERVICE_KEY"):
    os.environ.pop(key, None)

from app.services import aircraft_registration as reg  # noqa: E402
from app.services import flight_common as common  # noqa: E402
from app.services import schedule_store as sched  # noqa: E402

passed = 0


def check(name, condition, detail=""):
    global passed
    if condition:
        passed += 1
        print("OK  ", name)
    else:
        print("FAIL", name, detail)
        sys.exit(1)


# ---------- 1) 등록기호 ----------
class FakeRegistrations:
    def __init__(self):
        self.rows = {}
        self.full_reads = 0
        self.probes = 0

    def request(self, method, path, payload=None, extra_headers=None):
        assert path.startswith("/rest/v1/aircraft_registration_records")
        if method == "GET":
            self.full_reads += 1
            query = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
            limit = int(query["limit"][0])
            offset = int(query["offset"][0])
            rows = [self.rows[k] for k in sorted(self.rows)]
            return [dict(r) for r in rows[offset : offset + limit]]
        if method == "POST":
            for row in payload if isinstance(payload, list) else [payload]:
                self.rows[row["record_key"]] = dict(row)
            return None
        raise AssertionError(method)

    def get_with_count(self, path):
        self.probes += 1
        assert "select=updated_at" in path and "limit=1" in path, path
        rows = sorted(self.rows.values(), key=lambda r: r["updated_at"], reverse=True)[:1]
        return [{"updated_at": r["updated_at"]} for r in rows], len(self.rows)


fake = FakeRegistrations()
reg._supabase_usage_enabled = lambda: True
reg._supabase_request = fake.request
reg._supabase_get_with_count = fake.get_with_count


def row(date, flight, dep, arr, hl, updated):
    return {
        "record_key": f"{date}|{flight}|{dep}|{arr}",
        "flight_date": date,
        "flight": flight,
        "departure_code": dep,
        "arrival_code": arr,
        "registration_no": hl,
        "updated_at": updated,
        "saved_at": updated,
    }


fake.rows = {r["record_key"]: r for r in [
    row("2026-12-24", "KJ977", "ICN", "TSN", "HL8355", "2026-12-24T01:00:00.000Z"),
    row("2026-12-24", "KJ978", "TSN", "ICN", "HL8355", "2026-12-24T01:00:00.000Z"),
]}


def expire_cache():
    reg._registration_cache["expires"] = 0.0


reg._registration_cache.update({"records": None, "expires": 0.0, "sig": None, "loadedAt": 0.0})
first = reg._read_aircraft_registrations()
check("처음에는 전체를 읽음", len(first) == 2 and fake.full_reads == 1, fake.full_reads)

reg._read_aircraft_registrations()
check("5분 안에는 Supabase를 부르지 않음", fake.full_reads == 1 and fake.probes == 1, (fake.full_reads, fake.probes))

expire_cache()
again = reg._read_aircraft_registrations()
check("5분 뒤: 바뀐 것이 없으면 가벼운 확인만 하고 전체는 읽지 않음", fake.full_reads == 1 and fake.probes == 2 and len(again) == 2, (fake.full_reads, fake.probes))

# 다른 곳에서 기록이 하나 늘어남(개수가 바뀜) — 수정 시각이 예전 값이어도 알아챈다
fake.rows["2026-12-25|KJ283|ICN|NRT"] = row("2026-12-25", "KJ283", "ICN", "NRT", "HL7436", "2026-12-20T00:00:00.000Z")
expire_cache()
added = reg._read_aircraft_registrations()
check("개수가 바뀌면 전체를 다시 읽음", fake.full_reads == 2 and len(added) == 3, (fake.full_reads, len(added)))

# 다른 곳에서 등록기호가 바뀜(수정 시각이 바뀜)
fake.rows["2026-12-24|KJ977|ICN|TSN"] = row("2026-12-24", "KJ977", "ICN", "TSN", "HL7777", "2026-12-24T05:00:00.000Z")
expire_cache()
changed = reg._read_aircraft_registrations()
hl = {r["flight"]: r["registrationNo"] for r in changed}
check("수정 시각이 바뀌면 전체를 다시 읽어 새 등록기호를 씀", fake.full_reads == 3 and hl.get("KJ977") == "HL7777", (fake.full_reads, hl))

# 이 서버에서 저장하면 확인 값도 맞춰져서 다음 확인 때 전체를 다시 읽지 않는다
reg._save_aircraft_registrations([{
    "date": "2026-12-26", "flight": "KJ111", "departureCode": "ICN", "arrivalCode": "HKG",
    "registrationNo": "HL7000", "updatedAt": "2026-12-24T06:00:00.000Z",
}])
reads_after_save = fake.full_reads
expire_cache()
reg._read_aircraft_registrations()
check("이 서버에서 저장한 뒤 확인: 전체를 다시 읽지 않음", fake.full_reads == reads_after_save, (reads_after_save, fake.full_reads))

# 확인이 실패하면(예: Supabase 오류) 예전처럼 전체를 읽는다
reg._supabase_get_with_count = lambda path: (_ for _ in ()).throw(RuntimeError("down"))
expire_cache()
reg._read_aircraft_registrations()
check("확인 실패 시 전체 읽기로 대체", fake.full_reads == reads_after_save + 1)
reg._supabase_get_with_count = fake.get_with_count

# 6시간이 지나면 확인 값이 같아도 한 번은 전체를 읽는다
reg._read_aircraft_registrations()  # 확인 값 다시 맞춤(전체 1회)
base = fake.full_reads
reg._registration_cache["loadedAt"] -= reg._REGISTRATION_FULL_RELOAD_SECONDS + 1
expire_cache()
reg._read_aircraft_registrations()
check("6시간이 지나면 전체를 다시 읽음", fake.full_reads == base + 1, (base, fake.full_reads))


# ---------- 2) 최신 방 ----------
class FakeLatest:
    def __init__(self):
        self.row = None
        self.full = 0
        self.probe = 0

    def request(self, method, path, payload=None, extra_headers=None):
        assert path.startswith("/rest/v1/latest_schedule_rooms"), path
        if method == "GET":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
            select = query["select"][0]
            if select == "updated_at":
                self.probe += 1
                return [{"updated_at": self.row["updated_at"]}] if self.row else []
            self.full += 1
            return [json.loads(json.dumps(self.row))] if self.row else []
        if method == "POST":
            self.row = json.loads(json.dumps(payload))
            return [json.loads(json.dumps(self.row))]
        raise AssertionError(method)


latest = FakeLatest()
sched._supabase_usage_enabled = lambda: True
sched._supabase_request = latest.request
sched._remember_latest_row(None)
room = {"id": "r1", "name": "12/25", "rows": [{"flightNo": "KJ977", "registrationNo": ""}]}
latest.row = {"id": "default", "room": room, "saved_at": "2026-12-24T10:00:00", "updated_at": "2026-12-24T10:00:00"}

got = sched._read_latest_schedule()
check("최신 방: 처음에는 전체를 읽음", latest.full == 1 and got and got.get("name") == "12/25", latest.full)
for _ in range(5):
    sched._read_latest_schedule()
check("최신 방: 바뀌지 않았으면 updated_at 확인만(전체 읽기 없음)", latest.full == 1 and latest.probe == 5, (latest.full, latest.probe))

# 호출한 쪽이 받은 방을 고쳐도 기억한 값은 그대로
mutated = sched._read_latest_schedule()
mutated["name"] = "망가뜨림"
mutated["rows"].append({"flightNo": "ZZ999"})
clean = sched._read_latest_schedule()
check("받은 방을 고쳐도 다음 읽기에 영향 없음", clean["name"] == "12/25" and len(clean["rows"]) == 1, clean)

# 다른 곳에서 방이 바뀜
latest.row = {"id": "default", "room": {**room, "name": "12/26"}, "saved_at": "2026-12-24T11:00:00", "updated_at": "2026-12-24T11:00:00"}
full_before = latest.full
changed_room = sched._read_latest_schedule()
check("최신 방: updated_at이 바뀌면 전체를 다시 읽음", latest.full == full_before + 1 and changed_room["name"] == "12/26")

# 이 서버에서 저장하면 저장 응답으로 기억을 바꾼다 → 다음 읽기는 확인만
sched._write_latest_schedule_to_supabase({**room, "name": "12/27"})
full_before = latest.full
after_write = sched._read_latest_schedule()
check("저장 뒤 읽기: 전체를 다시 읽지 않고 저장한 방을 씀", latest.full == full_before and after_write["name"] == "12/27", (latest.full, after_write.get("name")))

# 1시간이 지나면 한 번은 전체를 읽는다
sched._latest_row_cache["loadedAt"] -= sched._LATEST_ROW_FULL_RELOAD_SECONDS + 1
full_before = latest.full
sched._read_latest_schedule()
check("최신 방: 1시간이 지나면 전체를 다시 읽음", latest.full == full_before + 1)


# ---------- 3) gzip 응답 ----------
class FakeResponse:
    def __init__(self, body, headers):
        self._body = body
        self.headers = headers

    def read(self):
        return self._body


payload = [{"a": "한글", "n": 1}]
zipped = FakeResponse(gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8")), {"Content-Encoding": "gzip"})
plain = FakeResponse(json.dumps(payload, ensure_ascii=False).encode("utf-8"), {})
empty = FakeResponse(b"", {})
check("gzip 응답을 풀어서 읽음", common._read_supabase_response(zipped) == payload)
check("압축 없는 응답도 그대로 읽음", common._read_supabase_response(plain) == payload)
check("빈 응답은 None", common._read_supabase_response(empty) is None)
check("요청 머리글에 Accept-Encoding: gzip", common._supabase_headers().get("Accept-Encoding") == "gzip")

print()
print(f"{passed}개 통과")
