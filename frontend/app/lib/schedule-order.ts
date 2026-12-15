/** Schedule Flight 목록의 사용자 지정(드래그) 순서 저장 — AFOCS SKD 화면과 홈 요약 카드가 함께 사용합니다. */
import type { MonitorRoom } from "./flight-types";

export function normalizeSummaryFlightKey(value: string) {
  return value.replace(/\s+/g, "").toUpperCase();
}

export function getScheduleFlightOrderStorageKey(room: MonitorRoom | null) {
  return `cargo_ops_schedule_flight_order_${room?.id || "latest"}`;
}

export function loadScheduleFlightOrder(storageKey: string) {
  if (typeof window === "undefined") return [];

  try {
    const raw = window.localStorage.getItem(storageKey);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed.map((value) => normalizeSummaryFlightKey(String(value))).filter(Boolean)
      : [];
  } catch {
    return [];
  }
}

export function saveScheduleFlightOrder(storageKey: string, order: string[]) {
  if (typeof window === "undefined") return;

  try {
    window.localStorage.setItem(storageKey, JSON.stringify(order));
  } catch {
    // 순서 저장 실패는 화면 동작을 막지 않습니다.
  }
}

/** 정렬 버튼(S: 변경 시간 / A: AFOCS SKD) 선택 — 같은 버튼을 한 번 더 눌러 해제하기 전까지 유지합니다(이 기기 기준). */
export type ScheduleSortMode = "manual" | "schedule" | "afocs";

export const SCHEDULE_SORT_MODE_STORAGE_KEY = "cargo_ops_schedule_sort_mode_v1";

export function loadScheduleSortMode(): ScheduleSortMode {
  if (typeof window === "undefined") return "manual";

  try {
    const raw = window.localStorage.getItem(SCHEDULE_SORT_MODE_STORAGE_KEY);
    return raw === "schedule" || raw === "afocs" ? raw : "manual";
  } catch {
    return "manual";
  }
}

export function saveScheduleSortMode(mode: ScheduleSortMode) {
  if (typeof window === "undefined") return;

  try {
    if (mode === "manual") {
      window.localStorage.removeItem(SCHEDULE_SORT_MODE_STORAGE_KEY);
    } else {
      window.localStorage.setItem(SCHEDULE_SORT_MODE_STORAGE_KEY, mode);
    }
  } catch {
    // 저장 실패는 화면 동작을 막지 않습니다(이번 화면에서만 적용).
  }
}

export function applyScheduleFlightOrder<T extends { flight: string }>(items: T[], manualOrder: string[]) {
  if (manualOrder.length === 0) return items;

  const orderMap = new Map(manualOrder.map((key, index) => [key, index]));

  return [...items].sort((a, b) => {
    const aKey = normalizeSummaryFlightKey(a.flight);
    const bKey = normalizeSummaryFlightKey(b.flight);
    const aIndex = orderMap.has(aKey) ? orderMap.get(aKey)! : Number.MAX_SAFE_INTEGER;
    const bIndex = orderMap.has(bKey) ? orderMap.get(bKey)! : Number.MAX_SAFE_INTEGER;

    if (aIndex !== bIndex) return aIndex - bIndex;
    return items.indexOf(a) - items.indexOf(b);
  });
}

/** 초기화면 Schedule Flight 번호 홀수/짝수 보기: all(전체) | odd(홀수 번호만) | even(짝수 번호만) */
export type ScheduleParityFilter = "all" | "odd" | "even";
export const SCHEDULE_PARITY_FILTER_STORAGE_KEY = "cargo_ops_schedule_parity_filter_v1";

export function loadScheduleParityFilter(): ScheduleParityFilter {
  if (typeof window === "undefined") return "all";
  try {
    const raw = window.localStorage.getItem(SCHEDULE_PARITY_FILTER_STORAGE_KEY);
    return raw === "odd" || raw === "even" ? raw : "all";
  } catch {
    return "all";
  }
}

export function saveScheduleParityFilter(mode: ScheduleParityFilter) {
  if (typeof window === "undefined") return;
  try {
    if (mode === "all") window.localStorage.removeItem(SCHEDULE_PARITY_FILTER_STORAGE_KEY);
    else window.localStorage.setItem(SCHEDULE_PARITY_FILTER_STORAGE_KEY, mode);
  } catch {
    // 저장소를 못 써도 화면 동작에는 영향 없음
  }
}

/** 카드 번호 표시: 1~20 ①~⑳, 21~35 ㉑~㉟, 36~50 ㊱~㊿, 그 이후는 (51) 형식 */
export function circledNumber(n: number): string {
  if (!Number.isFinite(n) || n < 1) return "";
  if (n <= 20) return String.fromCharCode(0x2460 + n - 1);
  if (n <= 35) return String.fromCharCode(0x3251 + n - 21);
  if (n <= 50) return String.fromCharCode(0x32b1 + n - 36);
  return `(${n})`;
}
