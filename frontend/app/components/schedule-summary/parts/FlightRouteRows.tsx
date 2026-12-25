"use client";

import { type MonitorRoom } from "../../../lib/flight-types";
import { type FlightAlertHistoryItem } from "../../../lib/flight-alerts";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  departureKey,
  fetchDepartureTimes,
  saveDepartureTime,
  type DepartureMap,
} from "../../../lib/departure-times";
import { normalizeSummaryFlightKey } from "../../../lib/schedule-order";
import { isFinalCompletedFlightStatus } from "../../../lib/flight-status";
import { openCsmChecklistWithFlights } from "../../../lib/csm-checklist";
import {
  formatApiLookupTime,
  formatCompactDateTime,
  getFlightRouteItems,
  getScheduledCountButtonStyle,
  getSortCircleButtonStyle,
  getTotalViewToggleStyle,
  getViewChipStyle,
  isItemInFocusWindow,
} from "../helpers";
import {
  csmTransferButtonStyle,
  csmTransferErrorStyle,
  csmTransferStatusStyle,
  infoValueStyle,
  scheduleMetaRowStyle,
  scheduleSummaryCardHeaderStyle,
  scheduleSummaryCardStyle,
  scheduleSummaryFlightListStyle,
  statsFilterRowStyle,
} from "../styles";
import { useFlightOrderState } from "../hooks/useFlightOrderState";
import { FlightItemCard } from "./FlightItemCard";

export function FlightRouteRows({
  room,
  flightAlertHistory = [],
  flightDeleting = false,
  onDeleteAlertHistoryItem,
  onUpdateAfocsSkd,
  onUpdateRegistration,
  onDeleteFlight,
  csmReport,
}: {
  room: MonitorRoom | null;
  flightAlertHistory?: FlightAlertHistoryItem[];
  flightDeleting?: boolean;
  onDeleteAlertHistoryItem?: (item: FlightAlertHistoryItem) => void;
  onUpdateAfocsSkd?: (flight: string, date: string, time: string) => void;
  onUpdateRegistration?: (flight: string, scheduleDate: string, departureCode: string, arrivalCode: string, registrationNo: string) => Promise<void>;
  onDeleteFlight?: (flight: string) => void;
  csmReport?: { text: string; workDate?: string };
}) {
  const baseItems = useMemo(() => getFlightRouteItems(room), [room]);
  const [expandedFlights, setExpandedFlights] = useState<Record<string, boolean>>({});
  const [pendingDeleteFlight, setPendingDeleteFlight] = useState("");
  // "DEL 편명": 편명(숫자)만 입력해 바로 삭제
  const [delMode, setDelMode] = useState(false);
  const [delInput, setDelInput] = useState("");
  const [delMessage, setDelMessage] = useState("");
  const {
    activeItems,
    canDragReorder,
    completedItems,
    draggingIndex,
    endDrag,
    handleParityChange,
    handleSortModeChange,
    items,
    onDragMove,
    orderNumbers,
    parityFilter,
    setViewMode,
    sortMode,
    startDrag,
    viewItems,
    viewMode,
    visibleItems,
  } = useFlightOrderState({ baseItems, room, setPendingDeleteFlight });
  // SSR/CSR Date.now() 차이를 피해 hydration mismatch(React #423)를 막습니다.
  const [focusNowMs, setFocusNowMs] = useState<number | null>(null);
  const [csmTransferStatus, setCsmTransferStatus] = useState("");
  const [csmTransferOk, setCsmTransferOk] = useState(true);

  // 인천 도착편 출발 일시(서버 저장, 표시용): 열 때·앱 복귀 때·1분마다 다시 읽는다.
  const [departureTimes, setDepartureTimes] = useState<DepartureMap>({});
  const loadDepartureTimes = useCallback(() => {
    fetchDepartureTimes()
      .then(setDepartureTimes)
      .catch(() => {
        /* 조회에 실패해도 카드는 그대로 표시한다 */
      });
  }, []);
  useEffect(() => {
    loadDepartureTimes();
    const timer = window.setInterval(loadDepartureTimes, 60_000);
    const onVisible = () => {
      if (document.visibilityState === "visible") loadDepartureTimes();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [loadDepartureTimes]);

  const handleUpdateDeparture = async (item: import("../types").FlightRouteItem, departure: string) => {
    const key = departureKey(item.scheduleDate, item.flight);
    const previous = departureTimes;
    // 화면에는 바로 반영하고, 저장에 실패하면 되돌린다.
    setDepartureTimes((prev) => {
      const next = { ...prev };
      if (departure) next[key] = { departure, updatedAt: new Date().toISOString() };
      else delete next[key];
      return next;
    });
    try {
      setDepartureTimes(await saveDepartureTime(item.scheduleDate, item.flight, departure));
    } catch (error) {
      setDepartureTimes(previous);
      throw error;
    }
  };

  const handleUpdateRegistration = onUpdateRegistration
    ? (item: import("../types").FlightRouteItem, registrationNo: string) =>
        onUpdateRegistration(item.flight, item.scheduleDate, item.departureCode, item.arrivalCode, registrationNo)
    : undefined;

  const toggleExpandFlight = (flight: string) => {
    const key = normalizeSummaryFlightKey(flight);
    setExpandedFlights((prev) => ({
      ...prev,
      [key]: !prev[key],
    }));
  };

  useEffect(() => {
    if (flightDeleting) return;
    setPendingDeleteFlight("");
  }, [flightDeleting]);

  useEffect(() => {
    setFocusNowMs(Date.now());
    const timer = window.setInterval(() => setFocusNowMs(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const handleSendToCsmChecklist = () => {
    // CSM 전달은 홀/짝으로 걸러 보는 것과 무관하게 현재 보기(진행중/완료/전체)의 모든 편을 보낸다
    const result = openCsmChecklistWithFlights(viewItems, csmReport);
    setCsmTransferOk(result.opened);
    setCsmTransferStatus(result.message);
  };

  const visibleFlightLabels = viewItems.map((item) => item.flight).join(", ");

  const handleDelByNumber = () => {
    const raw = delInput.trim().toUpperCase().replace(/[\s\-]+/g, "");
    if (!raw) return;
    if (!onDeleteFlight) return;
    const digits = raw.replace(/^[A-Z]+/, "").replace(/^0+(?=\d)/, "");
    const match = baseItems.find((item) => {
      const key = normalizeSummaryFlightKey(item.flight);
      if (/^[A-Z]+\d+$/.test(raw) && key === raw) return true;
      return key.replace(/^[A-Z]+/, "").replace(/^0+(?=\d)/, "") === digits;
    });
    if (!match) {
      setDelMessage(`${raw} 편이 Schedule Flight에 없습니다.`);
      return;
    }
    onDeleteFlight(match.flight);
    setDelMessage(`${match.flight} 삭제했습니다.`);
    setDelInput("");
  };

  return (
    <div style={{ display: "grid", gap: 10, padding: "2px 0 10px" }}>
      {/* AFOCS SKD Schedule Flight 선택 — 상태 필터 */}
      {items.length > 0 && (
        <div style={statsFilterRowStyle}>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <button
              type="button"
              onClick={() => setViewMode((prev) => (prev === "all" ? "active" : "all"))}
              title="예정(전체) 편 보기"
              style={getScheduledCountButtonStyle(viewMode === "all")}
            >
              예정 {items.length}편
            </button>
            <button
              type="button"
              onClick={() => setViewMode((prev) => (prev === "completed" ? "active" : "completed"))}
              title="완료 편만 보기"
              style={getViewChipStyle(viewMode === "completed", "completed")}
            >
              완료 {completedItems.length}편
            </button>
            <button
              type="button"
              onClick={() => setViewMode("active")}
              title="진행중 편만 보기"
              style={getViewChipStyle(viewMode === "active", "active")}
            >
              진행중 {activeItems.length}편
            </button>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            {completedItems.length > 0 && (
              <button
                type="button"
                onClick={() =>
                  setViewMode((prev) => (prev === "all" || prev === "completed" ? "active" : "all"))
                }
                style={getTotalViewToggleStyle(viewMode === "all" || viewMode === "completed")}
              >
                {viewMode === "all"
                  ? `총편수보기 ON (완료 ${completedItems.length}편)`
                  : viewMode === "completed"
                    ? `완료 ${completedItems.length}편 표시 중`
                    : `총편수보기 (완료 ${completedItems.length}편 숨김)`}
              </button>
            )}
            <button
              type="button"
              onClick={handleSendToCsmChecklist}
              title="편명(KJ 제외)과 SPOT(주기장)만 CSM CHECK LIST로 전달"
              style={csmTransferButtonStyle}
            >
              CSM 전달
            </button>
            <span style={{ fontSize: 11, color: "#94a3b8", fontWeight: 700 }}>정렬</span>
            <button
              type="button"
              onClick={() => handleSortModeChange("schedule")}
              title="변경 시간 기준 정렬"
              style={getSortCircleButtonStyle(sortMode === "schedule")}
            >
              S
            </button>
            <button
              type="button"
              onClick={() => handleSortModeChange("afocs")}
              title="AFOCS SKD 기준 정렬"
              style={getSortCircleButtonStyle(sortMode === "afocs")}
            >
              A
            </button>
            <button
              type="button"
              onClick={() => handleParityChange("odd")}
              title="번호가 홀수(①③⑤…)인 카드만 보기 · 한 번 더 누르면 해제"
              aria-pressed={parityFilter === "odd"}
              style={getSortCircleButtonStyle(parityFilter === "odd")}
            >
              홀
            </button>
            <button
              type="button"
              onClick={() => handleParityChange("even")}
              title="번호가 짝수(②④⑥…)인 카드만 보기 · 한 번 더 누르면 해제"
              aria-pressed={parityFilter === "even"}
              style={getSortCircleButtonStyle(parityFilter === "even")}
            >
              짝
            </button>
          </div>
        </div>
      )}
      {csmTransferStatus ? (
        <div style={csmTransferOk ? csmTransferStatusStyle : csmTransferErrorStyle}>
          {csmTransferStatus}
        </div>
      ) : null}

      {/* AFOCS SKD Schedule Flight 선택 — 요약 카드 */}
      {room && items.length > 0 && (
        <div style={scheduleSummaryCardStyle}>
          <div style={scheduleSummaryCardHeaderStyle}>
            <div style={{ fontSize: 15, fontWeight: 800, minWidth: 0, wordBreak: "break-word" }}>
              {room.name || "Schedule Flight"}
            </div>
            <div style={{ display: "flex", gap: 4, flexShrink: 0, marginLeft: 8 }}>
              <span style={{ fontSize: 11, color: "#b8c7db", fontWeight: 700 }}>총 {items.length}</span>
              <span style={{ fontSize: 11, color: "#34d399", fontWeight: 700 }}>✓{completedItems.length}</span>
              <span style={{ fontSize: 11, color: "#f87171", fontWeight: 700 }}>▶{activeItems.length}</span>
            </div>
          </div>
          <div style={scheduleSummaryFlightListStyle}>
            {visibleFlightLabels || "-"}
          </div>
          {onDeleteFlight ? (
            <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              <button
                type="button"
                data-del-mode-button
                onClick={() => {
                  setDelMode((on) => !on);
                  setDelMessage("");
                }}
                aria-pressed={delMode}
                style={{
                  padding: "5px 10px",
                  borderRadius: 8,
                  border: "1px solid rgba(248, 113, 113, 0.55)",
                  background: delMode ? "rgba(239, 68, 68, 0.35)" : "rgba(239, 68, 68, 0.12)",
                  color: "#fecaca",
                  fontSize: 12,
                  fontWeight: 900,
                  cursor: "pointer",
                }}
              >
                DEL 편명
              </button>
              {delMode ? (
                <>
                  <input
                    data-del-input
                    value={delInput}
                    autoFocus
                    inputMode="numeric"
                    placeholder="편명 숫자 (예: 285)"
                    aria-label="삭제할 편명 숫자 입력"
                    onChange={(event) => {
                      setDelInput(event.target.value);
                      setDelMessage("");
                    }}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") handleDelByNumber();
                    }}
                    style={{
                      width: 130,
                      padding: "5px 8px",
                      borderRadius: 8,
                      border: "1px solid rgba(248, 113, 113, 0.45)",
                      background: "#020617",
                      color: "#f8fafc",
                      fontSize: 14,
                      fontWeight: 800,
                    }}
                  />
                  <button
                    type="button"
                    data-del-submit
                    onClick={handleDelByNumber}
                    style={{
                      padding: "5px 10px",
                      borderRadius: 8,
                      border: "1px solid rgba(248, 113, 113, 0.55)",
                      background: "rgba(239, 68, 68, 0.22)",
                      color: "#fecaca",
                      fontSize: 12,
                      fontWeight: 900,
                      cursor: "pointer",
                    }}
                  >
                    삭제
                  </button>
                </>
              ) : null}
              {delMessage ? (
                <span data-del-message style={{ fontSize: 12, color: "#fca5a5", fontWeight: 750 }}>
                  {delMessage}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>
      )}

      {room ? (
        <div style={scheduleMetaRowStyle}>
          <span>
            조회범위 {formatCompactDateTime(room.startDateTime)} ~ {formatCompactDateTime(room.endDateTime)}
          </span>
          <span style={{ color: "#93c5fd" }}>
            마지막 API 확인 {formatApiLookupTime(room.lastFetchedAt)}
          </span>
        </div>
      ) : null}

      {visibleItems.length > 0 ? (
        visibleItems.map((item, index) => {
          const completed = isFinalCompletedFlightStatus(item.status);
          const focused =
            focusNowMs != null && !completed && isItemInFocusWindow(item, focusNowMs);

          return (
          <FlightItemCard key={`${normalizeSummaryFlightKey(item.flight)}-${item.route}`} canDragReorder={canDragReorder} orderNumber={orderNumbers.get(`${normalizeSummaryFlightKey(item.flight)}|${item.route}`) ?? index + 1} completed={completed} draggingIndex={draggingIndex} endDrag={endDrag} expandedFlights={expandedFlights} flightAlertHistory={flightAlertHistory} flightDeleting={flightDeleting} focused={focused} index={index} item={item} onDeleteAlertHistoryItem={onDeleteAlertHistoryItem} onDeleteFlight={onDeleteFlight} onDragMove={onDragMove} onUpdateAfocsSkd={onUpdateAfocsSkd} departure={departureTimes[departureKey(item.scheduleDate, item.flight)]?.departure || ""} onUpdateDeparture={handleUpdateDeparture} onUpdateRegistration={handleUpdateRegistration} pendingDeleteFlight={pendingDeleteFlight} setPendingDeleteFlight={setPendingDeleteFlight} startDrag={startDrag} toggleExpandFlight={toggleExpandFlight} />
          );
        })
      ) : items.length > 0 ? (
        <div style={{ ...infoValueStyle, color: "#b8c7db", fontSize: 13 }}>
          {viewMode === "completed"
            ? `표시할 완료 편이 없습니다. (완료 ${completedItems.length}편)`
            : `모든 편이 완료되었습니다. (완료 ${completedItems.length}편) '완료' 또는 '총편수보기'를 눌러 확인하세요.`}
        </div>
      ) : (
        <div style={infoValueStyle}>저장된 Schedule Flight가 없습니다.</div>
      )}
    </div>
  );
}
