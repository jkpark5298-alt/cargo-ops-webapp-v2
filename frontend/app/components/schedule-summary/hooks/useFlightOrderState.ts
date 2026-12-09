import { useEffect, useMemo, useState } from "react";
import {
  getScheduleFlightOrderStorageKey,
  loadScheduleFlightOrder,
  loadScheduleSortMode,
  normalizeSummaryFlightKey,
  saveScheduleFlightOrder,
  saveScheduleSortMode,
} from "../../../lib/schedule-order";
import { isFinalCompletedFlightStatus } from "../../../lib/flight-status";
import { sortFlightItemsByMode } from "../helpers";
import { FlightSortMode, FlightViewMode } from "../types";

export type UseFlightOrderStateParams = {
  baseItems: import("../types").FlightRouteItem[];
  room: import("../../../lib/flight-types").MonitorRoom | null;
  setPendingDeleteFlight: React.Dispatch<React.SetStateAction<string>>;
};

/** 목록 정렬(수동 드래그/예정/AFOCS)과 보기 모드 */
export function useFlightOrderState({
  baseItems,
  room,
  setPendingDeleteFlight,
}: UseFlightOrderStateParams) {
  const orderStorageKey = getScheduleFlightOrderStorageKey(room);
  const [manualOrder, setManualOrder] = useState<string[]>([]);
  const [sortMode, setSortMode] = useState<FlightSortMode>("manual");
  const [draggingIndex, setDraggingIndex] = useState<number | null>(null);
  const [startY, setStartY] = useState<number>(0);
  const [viewMode, setViewMode] = useState<FlightViewMode>("active");

  useEffect(() => {
    setManualOrder(loadScheduleFlightOrder(orderStorageKey));
    setPendingDeleteFlight("");
  }, [orderStorageKey]);

  // S/A 정렬 선택은 해제하기 전까지 유지합니다(새로고침·화면 이동 후에도). 서버 렌더와 맞추려고 마운트 뒤에 읽습니다.
  useEffect(() => {
    setSortMode(loadScheduleSortMode());
  }, []);

  const items = useMemo(
    () => sortFlightItemsByMode(baseItems, sortMode, manualOrder),
    [baseItems, sortMode, manualOrder],
  );

  const completedItems = useMemo(
    () => items.filter((item) => isFinalCompletedFlightStatus(item.status)),
    [items],
  );
  const activeItems = useMemo(
    () => items.filter((item) => !isFinalCompletedFlightStatus(item.status)),
    [items],
  );
  const visibleItems =
    viewMode === "completed" ? completedItems : viewMode === "all" ? items : activeItems;
  const canDragReorder = sortMode === "manual";

  const handleSortModeChange = (mode: "schedule" | "afocs") => {
    // 같은 버튼을 한 번 더 누르면 해제(직접 정렬로 복귀), 다른 버튼을 누르면 그 정렬로 바뀝니다.
    const next: FlightSortMode = sortMode === mode ? "manual" : mode;
    setSortMode(next);
    saveScheduleSortMode(next);
    setDraggingIndex(null);
  };

  const startDrag = (e: React.PointerEvent<HTMLDivElement>, index: number) => {
    if (!canDragReorder || e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDraggingIndex(index);
    setStartY(e.clientY);
  };

  const onDragMove = (e: React.PointerEvent<HTMLDivElement>, index: number) => {
    if (!canDragReorder || draggingIndex === null || draggingIndex !== index) return;
    const deltaY = e.clientY - startY;
    const threshold = 40; // Swap items if dragged past 40px

    if (deltaY > threshold) {
      const nextIndex = draggingIndex + 1;
      if (nextIndex < visibleItems.length) {
        const nextOrder = [...visibleItems.map((item) => normalizeSummaryFlightKey(item.flight))];
        const [moved] = nextOrder.splice(draggingIndex, 1);
        nextOrder.splice(nextIndex, 0, moved);
        setManualOrder(nextOrder);
        saveScheduleFlightOrder(orderStorageKey, nextOrder);
        setDraggingIndex(nextIndex);
        setStartY(e.clientY);
      }
    } else if (deltaY < -threshold) {
      const prevIndex = draggingIndex - 1;
      if (prevIndex >= 0) {
        const nextOrder = [...visibleItems.map((item) => normalizeSummaryFlightKey(item.flight))];
        const [moved] = nextOrder.splice(draggingIndex, 1);
        nextOrder.splice(prevIndex, 0, moved);
        setManualOrder(nextOrder);
        saveScheduleFlightOrder(orderStorageKey, nextOrder);
        setDraggingIndex(prevIndex);
        setStartY(e.clientY);
      }
    }
  };

  const endDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    e.currentTarget.releasePointerCapture(e.pointerId);
    setDraggingIndex(null);
  };

  return {
    activeItems,
    canDragReorder,
    completedItems,
    draggingIndex,
    endDrag,
    handleSortModeChange,
    items,
    onDragMove,
    setViewMode,
    sortMode,
    startDrag,
    viewMode,
    visibleItems,
  };
}
