"use client";

import { BACKEND_URL, apiAuthHeaders } from "./api-config";

/** Monthly Scheduled Flight 한 편 (서버 monthly_schedule_flights) */
export type MonthlyFlight = {
  recordKey: string;
  flightDate: string;
  flight: string;
  departureCode: string;
  arrivalCode: string;
  /** 월간 SKD ETD/ETA (YYYY-MM-DD HH:MM, 한국 시각) */
  skdTime: string;
  registrationNo: string;
  /** 편별 담당 지정(A/B/C). 비어 있으면 근무조 안에서 시간순 자동 배정 */
  assigneeSlot: string;
  /** 편별 조 지정: '' = 시간 기준 자동, 'YYYY-MM-DD|A/C/S' = 그 업무일자의 그 조에만 표시 */
  shiftOverride?: string;
  /** 인천 API 변경시각(오늘~3일 뒤 편만) */
  apiTime: string;
  /** 인천 API 예정시각(변경 전). 'API 변경 예정 → 변경' 표시에 사용 */
  apiSchedTime: string;
  apiRemark: string;
  apiGate: string;
  apiUpdatedAt: string;
  source: string;
  /** 서버 점검: 마지막 인천 API 갱신에서 API 와 짝을 찾지 못한 편(없으면 정상) */
  apiCheck?: MonthlyApiCheck;
};

export type MonthlyApiCheck =
  /** SKD 행: 같은 편이 API 에는 다른 시각(12시간 넘게 차이)으로 등록되어 있음 */
  | { kind: "moved"; apiTime: string; apiRecordKey: string; gapMinutes: number }
  /** API 에만 있는 행: 같은 편의 SKD 행이 따로 있음 */
  | { kind: "moved-from"; skdTime: string; skdRecordKey: string; gapMinutes: number }
  /** SKD 행: API 에서 같은 편을 찾을 수 없음 */
  | { kind: "missing" };

export type MonthlyAssignee = {
  flightDate: string;
  shift: ShiftCode;
  nameA: string;
  nameB: string;
  nameC: string;
  /** 담당 칸 수: 2(A·B, 기본) / 3(A·B·C) */
  slotCount?: number;
};

export type MonthlyScheduleData = {
  title: string;
  window: { start: string; end: string; monthLast: string };
  flights: MonthlyFlight[];
  assignees: MonthlyAssignee[];
  apiRefreshedAt: string;
};

export type ShiftCode = "A" | "C" | "S";
export type SlotCode = "A" | "B" | "C";
/** 1: 실시간(API 반영, 오늘·내일·모레) / 2: 월간 SKD(추정, API 미반영) */
export type ViewType = 1 | 2;

export const SHIFTS: { code: ShiftCode; label: string; range: string }[] = [
  { code: "A", label: "A조", range: "06:31~14:00" },
  { code: "C", label: "C조", range: "14:01~23:59" },
  { code: "S", label: "S조", range: "22:01~익일 06:30" },
];
export const SLOTS: SlotCode[] = ["A", "B", "C"];

/** 새 입력 한 줄 (저장 요청 단위) */
export type MonthlyInputRecord = {
  flight: string;
  skdTime: string;
  departureCode: string;
  arrivalCode: string;
  registrationNo: string;
};

// ── 날짜·시간 ──────────────────────────────────────────────────────────
/** 한국 시각 기준 오늘(YYYY-MM-DD) */
export function todayKst(nowMs: number = Date.now()): string {
  return new Date(nowMs + 9 * 3600_000).toISOString().slice(0, 10);
}

export function addDays(dateStr: string, days: number): string {
  const [y, m, d] = dateStr.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return dt.toISOString().slice(0, 10);
}

export function datesBetween(start: string, end: string): string[] {
  const out: string[] = [];
  for (let d = start; d <= end && out.length < 70; d = addDays(d, 1)) out.push(d);
  return out;
}

/** 유형 1에서 고를 수 있는 일자: 오늘·내일·모레 */
export function type1Dates(today: string = todayKst()): string[] {
  return [today, addDays(today, 1), addDays(today, 2)];
}

/** 월간 SKD 에는 없고 인천 API 에서만 가져온 편(SKD 미입력) */
export function isSkdMissing(flight: MonthlyFlight): boolean {
  return !flight.skdTime;
}

/**
 * 화면에 쓸 ETD/ETA: 유형 1은 API 변경시각 우선.
 * 유형 2는 인천 API 를 쓰지 않고 월간 SKD 시각만 쓴다(등록번호/AFOCS 엑셀을 올렸다면 그 시각이 월간 SKD 에 반영되어 있다).
 */
export function displayTime(flight: MonthlyFlight, viewType: ViewType): string {
  if (viewType === 1) return flight.apiTime || flight.skdTime || flight.apiSchedTime;
  return flight.skdTime;
}

/**
 * 근무조에 속하는지. 선택 일자 D 기준
 * 업무일자 D 기준 A조 D 06:31~14:00 / C조 D 14:01~23:59 / S조 D 22:01 ~ D+1 06:30
 * (조를 먼저 고르므로 22:01~23:59 편은 C조·S조 어느 쪽을 골라도 표시된다)
 */
export function isInShift(time: string, date: string, shift: ShiftCode): boolean {
  if (!time || time.length < 16) return false;
  const day = time.slice(0, 10);
  const hm = time.slice(11, 16);
  if (shift === "A") return day === date && hm >= "06:31" && hm <= "14:00";
  if (shift === "C") return day === date && hm >= "14:01" && hm <= "23:59";
  return (day === date && hm >= "22:01") || (day === addDays(date, 1) && hm <= "06:30");
}

/** 편별 조 지정 값 해석('2026-11-11|A' → {date, shift}). 없으면 null */
export function parseShiftOverride(value?: string): { date: string; shift: ShiftCode } | null {
  const m = /^(\d{4}-\d{2}-\d{2})\|([ACS])$/.exec(String(value || ""));
  return m ? { date: m[1], shift: m[2] as ShiftCode } : null;
}

/** 이 일자·조에 표시할 편: 조를 직접 지정한 편은 지정한 일자·조에만, 나머지는 시간 기준 */
export function belongsToShift(f: MonthlyFlight, date: string, shift: ShiftCode, viewType: ViewType): boolean {
  if (viewType === 2 && !f.skdTime) return false; // 유형 2는 API 에만 있는 편(SKD 미입력)을 보여 주지 않는다
  const override = parseShiftOverride(f.shiftOverride);
  if (override) return override.date === date && override.shift === shift;
  return isInShift(displayTime(f, viewType), date, shift);
}

export function flightsForShift(flights: MonthlyFlight[], date: string, shift: ShiftCode, viewType: ViewType) {
  return flights
    .filter((f) => belongsToShift(f, date, shift, viewType))
    .sort((a, b) => displayTime(a, viewType).localeCompare(displayTime(b, viewType)) || a.flight.localeCompare(b.flight));
}

/**
 * 담당 배정 순서: 인천 API 시각(없으면 SKD 시각) 기준 시간순. 유형 1·2 어느 화면이든 같은 편은 같은 담당이 되도록
 * 화면에 보이는 시각이 아니라 이 기준으로 순서를 정한다.
 */
export function sortForAssignment(list: MonthlyFlight[]): MonthlyFlight[] {
  const key = (f: MonthlyFlight) => f.apiTime || f.skdTime || f.apiSchedTime;
  return [...list].sort((a, b) => key(a).localeCompare(key(b)) || a.flight.localeCompare(b.flight));
}

/** 사용할 담당 칸: 기본 A·B, 3칸 선택 시 A·B·C */
export function activeSlots(count?: number): SlotCode[] {
  return count === 3 ? [...SLOTS] : SLOTS.slice(0, 2);
}

/**
 * 근무조 안 시간순으로 사용 칸(active)을 이어서 자동 배정한다.
 * - 맨 위 편은 직접 지정한 값이 있으면 그 담당, 없으면 첫 칸(A).
 * - 그다음 편부터는 바로 앞 편의 담당 다음 칸을 쓴다(A→B→A… / 맨 위가 B이면 B→A→B…, 3칸이면 …→C→A).
 * - 편별로 직접 지정한 값(사용 칸에 있는 값)은 그대로 쓰고, 그 뒤 편은 그 담당 다음부터 이어진다.
 */
export function assignSlots(list: MonthlyFlight[], active: SlotCode[] = [...SLOTS]): Record<string, SlotCode> {
  const result: Record<string, SlotCode> = {};
  let previous: SlotCode | null = null;
  list.forEach((f) => {
    const fixed = String(f.assigneeSlot || "").toUpperCase() as SlotCode;
    let slot: SlotCode;
    if (active.includes(fixed)) {
      slot = fixed;
    } else if (previous === null) {
      slot = active[0];
    } else {
      slot = active[(active.indexOf(previous) + 1) % active.length];
    }
    result[f.recordKey] = slot;
    previous = slot;
  });
  return result;
}

/** 도착지가 비어 있고 출발지가 인천이 아니면 도착은 ICN (KJ 편은 인천 출발 또는 도착) */
export function arrivalOf(f: Pick<MonthlyFlight, "departureCode" | "arrivalCode">): string {
  const dep = String(f.departureCode || "").toUpperCase();
  const arr = String(f.arrivalCode || "").toUpperCase();
  return arr || (dep && dep !== "ICN" ? "ICN" : "");
}

export function departureOf(f: Pick<MonthlyFlight, "departureCode" | "arrivalCode">): string {
  const dep = String(f.departureCode || "").toUpperCase();
  const arr = String(f.arrivalCode || "").toUpperCase();
  return dep || (arr && arr !== "ICN" ? "ICN" : "");
}

/** 이 담당자가 맡은 편은 행 전체를 굵은 글씨 + 아래쪽 굵은 노란 테두리로 강조한다 */
export const HIGHLIGHT_ASSIGNEE = "박종규";

/** 배정된 칸(slot)의 담당 이름이 강조 대상인지 */
export function isHighlightedAssignee(
  slot: SlotCode,
  names?: Pick<MonthlyAssignee, "nameA" | "nameB" | "nameC"> | null,
): boolean {
  const name = String((slot === "A" ? names?.nameA : slot === "B" ? names?.nameB : names?.nameC) || "").trim();
  return name === HIGHLIGHT_ASSIGNEE;
}

/** 담당 표시: 이름이 있으면 'A(홍길동)', 없으면 'A' */
export function assigneeLabel(slot: SlotCode, names?: Pick<MonthlyAssignee, "nameA" | "nameB" | "nameC"> | null): string {
  const name = String((slot === "A" ? names?.nameA : slot === "B" ? names?.nameB : names?.nameC) || "").trim();
  return name ? `${slot}(${name})` : slot;
}

export function isIcnDeparture(f: Pick<MonthlyFlight, "departureCode" | "arrivalCode">) {
  return departureOf(f) === "ICN";
}

/** 변경 표시용 시각: 선택한 일자와 날짜가 같으면 'HH:MM', 다르면 'MM-DD HH:MM' */
export function formatChangeTime(value: string, date: string): string {
  if (!value || value.length < 16) return value || "";
  return value.slice(0, 10) === date ? value.slice(11, 16) : value.slice(5, 16);
}

export type TimeChangeLabel = "API 변경" | "AFOCS 대비" | "불일치";

/** AFOCS(월간 SKD)와 인천 API 시각이 이 분 이상 다르면 '불일치'로 경고한다 */
export const MISMATCH_MINUTES = 10;

function minutesBetween(a: string, b: string): number | null {
  const parse = (v: string) => {
    const m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/.exec(v || "");
    return m ? Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) / 60000 : null;
  };
  const x = parse(a);
  const y = parse(b);
  return x === null || y === null ? null : Math.abs(y - x);
}

export function formatGap(minutes: number): string {
  if (minutes < 60) return `${minutes}분`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h}시간 ${m}분` : `${h}시간`;
}

/**
 * 유형 1 시각 안내(없으면 빈 배열).
 * - API 변경: 인천 API 예정시각 → 변경시각 (둘이 다를 때만. 실제로 API 시각이 바뀐 것)
 * - AFOCS 대비: 월간 SKD(AFOCS) 시각과 현재 API 시각의 차이. AFOCS 값이 바뀐 것이 아니라 비교이다.
 *   AFOCS 가 API 예정시각과 같으면 'API 변경' 과 같은 내용이므로 생략한다.
 * - 불일치: AFOCS 와 현재 API 시각이 MISMATCH_MINUTES 분 이상 다르면 'AFOCS 대비' 대신 경고로 표시한다.
 */
export function timeChangeLines(f: MonthlyFlight, date: string): { label: TimeChangeLabel; text: string }[] {
  const lines: { label: TimeChangeLabel; text: string }[] = [];
  const current = f.apiTime || "";
  if (!current) return lines;
  if (f.apiSchedTime && f.apiSchedTime !== current) {
    lines.push({ label: "API 변경", text: `${formatChangeTime(f.apiSchedTime, date)} → ${formatChangeTime(current, date)}` });
  }
  if (f.skdTime && f.skdTime !== current && f.skdTime !== f.apiSchedTime) {
    const gap = minutesBetween(f.skdTime, current);
    if (gap !== null && gap >= MISMATCH_MINUTES) {
      lines.push({ label: "불일치", text: `⚠ AFOCS ${formatChangeTime(f.skdTime, date)} ↔ API ${formatChangeTime(current, date)} (${formatGap(gap)} 차이)` });
    } else {
      lines.push({ label: "AFOCS 대비", text: `${formatChangeTime(f.skdTime, date)} → ${formatChangeTime(current, date)}` });
    }
  }
  return lines;
}

/**
 * 월간 SKD 와 인천 API 가 맞지 않는 편의 경고 문구(서버가 apiCheck 로 판정, 유형 1에서만 표시).
 * removable 이면 SKD 행이므로 '정리(삭제)' 버튼을 함께 보여 준다. moveTo 는 담당 지정을 옮겨 줄 API 행.
 */
export function apiCheckNotice(f: MonthlyFlight, date: string): { text: string; removable: boolean; moveTo?: string } | null {
  const c = f.apiCheck;
  if (!c) return null;
  if (c.kind === "moved") {
    return {
      text: `⚠ API에는 ${formatChangeTime(c.apiTime, date)} 등록 (${formatGap(c.gapMinutes)} 차이)`,
      removable: true,
      moveTo: c.apiRecordKey,
    };
  }
  if (c.kind === "moved-from") {
    return { text: `⚠ SKD ${formatChangeTime(c.skdTime, date)} 행과 같은 편 의심 (${formatGap(c.gapMinutes)} 차이)`, removable: false };
  }
  return { text: "⚠ API에 없음 (결항·입력 확인)", removable: true };
}

/** '2026-11-06 23:15' → '11-06 23:15' */
export function shortDateTime(value: string) {
  return value && value.length >= 16 ? `${value.slice(5, 10)} ${value.slice(11, 16)}` : value || "";
}

// ── 입력 파싱 (엑셀 붙여넣기·파일) ──────────────────────────────────────
function pad2(n: number) {
  return String(n).padStart(2, "0");
}

/** 엑셀 셀 값 → 'YYYY-MM-DD HH:MM'. 엑셀 날짜 일련번호(숫자)와 여러 문자열 형식을 받는다. */
export function parseSkdDateTime(value: unknown, dateHint?: unknown): string {
  if (value instanceof Date && !Number.isNaN(value.getTime())) {
    return `${value.getFullYear()}-${pad2(value.getMonth() + 1)}-${pad2(value.getDate())} ${pad2(value.getHours())}:${pad2(value.getMinutes())}`;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    // 시각만 있는 칸(하루의 비율, 예: 0.5 = 12:00) + 별도 일자 칸
    if (value >= 0 && value < 1 && dateHint !== undefined) {
      const datePart = parseDateOnly(dateHint);
      const minutes = Math.round(value * 1440) % 1440;
      return datePart ? `${datePart} ${pad2(Math.floor(minutes / 60))}:${pad2(minutes % 60)}` : "";
    }
    if (value >= 1 && value < 100000) {
      const dt = new Date(Math.round((value - 25569) * 86400) * 1000); // 엑셀 일련번호 → 같은 벽시계(UTC 필드로 읽음)
      return `${dt.getUTCFullYear()}-${pad2(dt.getUTCMonth() + 1)}-${pad2(dt.getUTCDate())} ${pad2(dt.getUTCHours())}:${pad2(dt.getUTCMinutes())}`;
    }
    return "";
  }
  const text = String(value ?? "").trim().replace(/T/, " ").replace(/\./g, "-").replace(/\//g, "-");
  let m = text.match(/^(\d{4})-?(\d{1,2})-?(\d{1,2})\s*(\d{1,2}):?(\d{2})/);
  if (m) {
    const [, y, mo, d, h, mi] = m;
    return `${y}-${pad2(+mo)}-${pad2(+d)} ${pad2(+h)}:${mi}`;
  }
  // 시각만 있고 일자는 별도 칸(dateHint)인 경우
  m = text.match(/^(\d{1,2}):(\d{2})$/);
  if (m && dateHint !== undefined) {
    const datePart = parseDateOnly(dateHint);
    return datePart ? `${datePart} ${pad2(+m[1])}:${m[2]}` : "";
  }
  return "";
}

/** 일자 칸 값 → 'YYYY-MM-DD' (엑셀 일련번호·문자열) */
function parseDateOnly(value: unknown): string {
  if (typeof value === "number" && value >= 1) return parseSkdDateTime(Math.floor(value)).slice(0, 10);
  if (value instanceof Date) return parseSkdDateTime(value).slice(0, 10);
  const m = String(value ?? "").trim().match(/^(\d{4})[-./]?(\d{1,2})[-./]?(\d{1,2})/);
  return m ? `${m[1]}-${pad2(+m[2])}-${pad2(+m[3])}` : "";
}

const HEADER_ALIASES: Record<keyof MonthlyInputRecord | "date", string[]> = {
  flight: ["편명", "flight", "flightno", "flightid"],
  registrationNo: ["등록기호", "등록번호", "hl", "hlnbr", "registration", "registrationno"],
  departureCode: ["dep", "출발", "출발지", "출발지코드", "출발공항", "departure", "origin", "from"],
  // AFOCS 엑셀은 도착지 열 이름이 APR(Airport)인 경우가 있다
  arrivalCode: ["arr", "apr", "arrcode", "도착", "도착지", "도착지코드", "도착공항", "arrival", "dest", "destination", "to"],
  skdTime: ["etd/eta", "etdeta", "etd", "eta", "skd", "afocsskd", "시간", "시각"],
  date: ["일자", "날짜", "운항일자", "date"],
};

const normHeader = (v: unknown) => String(v ?? "").replace(/\s+/g, "").toLowerCase();

function findHeaderIndex(matrix: unknown[][]): number {
  for (let i = 0; i < Math.min(matrix.length, 30); i++) {
    const cells = (matrix[i] || []).map(normHeader);
    if (cells.some((c) => HEADER_ALIASES.flight.includes(c))) return i;
  }
  return -1;
}

export type ParseResult = { records: MonthlyInputRecord[]; skipped: { line: number; reason: string }[] };

/**
 * 표(행렬)를 월간 SKD 입력으로 변환한다.
 * 머리글(편명/등록기호/DEP/ARR/ETD·ETA)이 있으면 그 위치로, 없으면 이 순서로 읽는다: 편명, 등록기호, DEP, ARR, ETD/ETA
 */
export function parseSkdMatrix(matrix: unknown[][]): ParseResult {
  const records: MonthlyInputRecord[] = [];
  const skipped: ParseResult["skipped"] = [];
  const headerIdx = findHeaderIndex(matrix);
  const col: Record<string, number> = { flight: 0, registrationNo: 1, departureCode: 2, arrivalCode: 3, skdTime: 4, date: -1 };
  if (headerIdx >= 0) {
    Object.keys(col).forEach((k) => (col[k] = -1));
    (matrix[headerIdx] || []).forEach((cell, i) => {
      const h = normHeader(cell);
      (Object.keys(HEADER_ALIASES) as (keyof typeof HEADER_ALIASES)[]).forEach((key) => {
        if (col[key] < 0 && HEADER_ALIASES[key].includes(h)) col[key] = i;
      });
    });
  }
  const start = headerIdx >= 0 ? headerIdx + 1 : 0;
  for (let r = start; r < matrix.length; r++) {
    const row = matrix[r] || [];
    if (row.every((c) => String(c ?? "").trim() === "")) continue;
    const get = (k: string) => (col[k] >= 0 ? row[col[k]] : undefined);
    const flightRaw = String(get("flight") ?? "").replace(/[\s-]+/g, "").toUpperCase();
    const fm = flightRaw.match(/^([A-Z]{2})0*(\d{1,4})$/);
    const flight = fm ? `${fm[1]}${fm[2]}` : flightRaw;
    const line = r + 1;
    if (!/^KJ\d{2,4}$/.test(flight)) {
      skipped.push({ line, reason: flight ? `KJ 편이 아님(${flight})` : "편명 없음" });
      continue;
    }
    const skdTime = parseSkdDateTime(get("skdTime"), col.date >= 0 ? get("date") : undefined);
    if (!skdTime) {
      skipped.push({ line, reason: `${flight} ETD/ETA 형식을 읽지 못함` });
      continue;
    }
    const hlRaw = String(get("registrationNo") ?? "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    const registrationNo = /^\d{4,5}$/.test(hlRaw) ? `HL${hlRaw}` : /^HL\d{4,5}$/.test(hlRaw) ? hlRaw : "";
    let departureCode = String(get("departureCode") ?? "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    let arrivalCode = String(get("arrivalCode") ?? "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    // 한쪽만 있으면 다른 쪽은 인천(ICN)으로 채운다
    if (departureCode && departureCode !== "ICN" && !arrivalCode) arrivalCode = "ICN";
    else if (arrivalCode && arrivalCode !== "ICN" && !departureCode) departureCode = "ICN";
    records.push({ flight, skdTime, departureCode, arrivalCode, registrationNo });
  }
  return { records, skipped };
}

/** 엑셀에서 복사한 텍스트(탭 구분) → 표 */
export function textToMatrix(text: string): string[][] {
  return String(text || "")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => (line.includes("\t") ? line.split("\t") : line.split(/\s{2,}|,/)).map((c) => c.trim()));
}

// ── 서버 API ────────────────────────────────────────────────────────────
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BACKEND_URL}${path}`, { cache: "no-store", ...init });
  const json = await res.json().catch(() => ({}));
  if (!res.ok || json.success === false) {
    throw new Error(json.detail || json.message || `요청 실패 (${res.status})`);
  }
  return json as T;
}

const writeInit = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json", ...apiAuthHeaders() },
  body: body === undefined ? undefined : JSON.stringify(body),
});

/** refresh: 인천 API 최신값 반영 요청(서버가 3분 이내 재요청은 생략) / force: 새로고침 버튼 — 간격과 관계없이 즉시 다시 조회 */
export function fetchMonthlySchedule(refresh = false, force = false) {
  const query = refresh ? `?refresh=true${force ? "&force=true" : ""}` : "";
  return request<MonthlyScheduleData & { success: boolean }>(`/flights/monthly-schedule${query}`);
}

export function saveMonthlyRecords(records: MonthlyInputRecord[], options: { replaceDates?: boolean; source?: string } = {}) {
  return request<{ saved: number; removed: number; invalid: number; outsideWindow: number; registrationSaved: number; dates: string[] }>(
    "/flights/monthly-schedule",
    writeInit("POST", { records, replaceDates: options.replaceDates ?? true, source: options.source || "manual" }),
  );
}

/** 등록번호/AFOCS 엑셀의 일자 + ETD/ETA(변경 시각) */
export type AfocsTimeItem = {
  flight: string;
  /** YYYY-MM-DD */
  date: string;
  /** HH:mm */
  time: string;
  departureCode?: string;
  arrivalCode?: string;
  registrationNo?: string;
};

export type AfocsTimesResult = { updated: number; added: number; unchanged: number; skipped: number; outsideWindow: number };

/** 엑셀의 변경 시각을 월간 SKD 에 반영(편명+일자 기준, 없는 편은 추가, 마지막 업로드 우선) */
export function applyAfocsTimesToMonthly(items: AfocsTimeItem[]) {
  return request<AfocsTimesResult>("/flights/monthly-schedule/afocs-times", writeInit("POST", { items }));
}

/** moveTo: 시간이 바뀐 편을 API 행으로 정리할 때, 직접 지정한 담당을 옮겨 줄 행의 recordKey */
export function deleteMonthlyFlight(recordKey: string, moveTo?: string) {
  const query = moveTo ? `?moveTo=${encodeURIComponent(moveTo)}` : "";
  return request(`/flights/monthly-schedule/${encodeURIComponent(recordKey)}${query}`, writeInit("DELETE"));
}

export function setMonthlyAssigneeSlot(recordKey: string, slot: string) {
  return request<{ flight: MonthlyFlight }>("/flights/monthly-schedule/assignee-slot", writeInit("POST", { recordKey, slot }));
}

/** 편별 조 지정(''이면 시간 기준 자동으로 복귀) */
export function setMonthlyShiftOverride(recordKey: string, shift: string) {
  return request<{ flight: MonthlyFlight }>("/flights/monthly-schedule/shift", writeInit("POST", { recordKey, shift }));
}

export function saveMonthlyAssignees(value: MonthlyAssignee) {
  return request<{ assignee: MonthlyAssignee }>("/flights/monthly-schedule/assignees", writeInit("POST", value));
}
