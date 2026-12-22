"use client";

import { getComputedFlightStatus, getFlightNoColor } from "../../lib/flight-status";
import {
  formatFlightDisplayWithMarker,
  getAutoRefreshExcludeReason,
  getEditableHlValue,
  getFlightKeyFromRow,
  getRefreshExcludeReason,
  getRowBackground,
  getRowKey,
  getSelectionKey,
  getStatusColor,
  isFinalCompletedRow,
} from "../lib/helpers";
import { tdStyle, thStyle } from "../styles";
import { HlRegistrationInput } from "./HlRegistrationInput";

export type QueryResultsTableProps = {
  /** '조회 제외 해제' 켜짐: 자동 제외된 편마다 포함 체크칸을 보여 준다 */
  excludeEditMode?: boolean;
  onToggleExcludeRelease?: (row: import("../../lib/flight-types").FlightRow, idx: number) => void;
  fixed: boolean;
  flightMode: import("../lib/schedule-slots").FlightMode;
  handleHlInlineDraftChange: (flight: string, value: string) => void;
  handleToggleScheduleSelection: (row: import("../../lib/flight-types").FlightRow, idx: number) => void;
  hlInlineDrafts: Record<string, string>;
  hlNumberMap: Record<string, string>;
  rows: import("../../lib/flight-types").FlightRow[];
  selectedScheduleKeys: Record<string, boolean>;
};

/** 편명 조회 결과 표 */
export function QueryResultsTable({
  excludeEditMode = false,
  onToggleExcludeRelease,
  fixed,
  flightMode,
  handleHlInlineDraftChange,
  handleToggleScheduleSelection,
  hlInlineDrafts,
  hlNumberMap,
  rows,
  selectedScheduleKeys,
}: QueryResultsTableProps) {
  return (
    <>
      {(flightMode === "query" || (flightMode === "edit" && !fixed)) && (
          <div style={{ marginTop: 30, overflowX: "auto" }}>
            <table
              style={{
                width: "100%",
                borderCollapse: "collapse",
                minWidth: 1200,
                background: "#081427",
                border: "1px solid #22314e",
              }}
            >
              <thead>
                <tr style={{ background: "#18263f" }}>
                  <th style={thStyle}>선택</th>
                  {excludeEditMode ? <th style={thStyle}>제외 해제</th> : null}
                  <th style={thStyle}>현황</th>
                  <th style={thStyle}>편명</th>
                  <th style={thStyle}>등록기호</th>
                  <th style={thStyle}>출발지코드</th>
                  <th style={thStyle}>출발지공항명</th>
                  <th style={thStyle}>도착지코드</th>
                  <th style={thStyle}>도착지공항명</th>
                  <th style={thStyle}>예정일시</th>
                  <th style={thStyle}>변경일시</th>
                  <th style={thStyle}>게이트</th>
                  <th style={thStyle}>터미널</th>
                  <th style={thStyle}>마스터 편명</th>
                  <th style={thStyle}>코드쉐어</th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && (
                  <tr>
                    <td style={tdStyle} colSpan={excludeEditMode ? 15 : 14}>
                      조회 결과가 없습니다.
                    </td>
                  </tr>
                )}
                {rows.map((r, i) => {
                  const selectionKey = getSelectionKey(r, i);
                  const finalCompleted = isFinalCompletedRow(r);
                  const selected = Boolean(selectedScheduleKeys[selectionKey]);

                  return (
                    <tr
                      key={getRowKey(r, i)}
                      style={{
                        borderBottom: "1px solid #2b4269",
                        background: getRowBackground(r),
                        opacity: finalCompleted ? 0.72 : 1,
                      }}
                    >
                      <td style={tdStyle}>
                        <label
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: 6,
                            cursor: finalCompleted ? "not-allowed" : "pointer",
                          }}
                          title={finalCompleted ? `${getRefreshExcludeReason(r)}: API 재조회 제외` : "Schedule Flight 추가 선택"}
                        >
                          <input
                            type="checkbox"
                            checked={selected}
                            disabled={finalCompleted}
                            onChange={() => handleToggleScheduleSelection(r, i)}
                          />
                        </label>
                        {finalCompleted && (
                          <div style={{ color: "#94a3b8", fontSize: 11, marginTop: 4 }}>
                            조회 제외
                            <br />
                            {getRefreshExcludeReason(r)}
                          </div>
                        )}
                      </td>
                      {excludeEditMode ? (
                        <td style={tdStyle}>
                          {getAutoRefreshExcludeReason(r) ? (
                            <label
                              style={{ display: "inline-flex", alignItems: "center", gap: 6, cursor: "pointer" }}
                              title="체크하면 조회 제외를 풀어 Schedule Flight 추가와 API 재조회에 포함"
                            >
                              <input
                                type="checkbox"
                                checked={Boolean(r.refreshExcludeReleased)}
                                onChange={() => onToggleExcludeRelease?.(r, i)}
                                aria-label={`${getFlightKeyFromRow(r)} 조회 제외 해제`}
                              />
                            </label>
                          ) : (
                            <span style={{ color: "#64748b", fontSize: 11 }}>-</span>
                          )}
                        </td>
                      ) : null}
                      <td
                        style={{
                          ...tdStyle,
                          color: getStatusColor(r),
                          fontWeight: 700,
                        }}
                      >
                        {getComputedFlightStatus(r)}
                      </td>
                      <td style={{ ...tdStyle, color: getFlightNoColor(r.departureCode, r.arrivalCode) }}>
                        {getComputedFlightStatus(r) === "결항" ? <span data-canceled-mark style={{ color: "#ff3b3b", fontWeight: 900, marginRight: 4 }}>(결항)</span> : null}
{formatFlightDisplayWithMarker(r, hlInlineDrafts)}
                      </td>
                      <td style={tdStyle}>
                        <HlRegistrationInput
                          flightKey={getFlightKeyFromRow(r)}
                          rowIndex={i}
                          value={getEditableHlValue(r, hlNumberMap, hlInlineDrafts)}
                          onChange={(value) => handleHlInlineDraftChange(getFlightKeyFromRow(r), value)}
                        />
                      </td>
                      <td style={tdStyle}>{r.departureCode || "-"}</td>
                      <td style={tdStyle}>{r.departureName || "-"}</td>
                      <td style={tdStyle}>{r.arrivalCode || "-"}</td>
                      <td style={tdStyle}>{r.arrivalName || "-"}</td>
                      <td style={tdStyle}>{r.formattedScheduleTime || "-"}</td>
                      <td style={tdStyle}>{r.formattedEstimatedTime || "-"}</td>
                      <td style={tdStyle}>{r.gatenumber || "-"}</td>
                      <td style={tdStyle}>{r.terminalid || "-"}</td>
                      <td style={tdStyle}>{r.masterflightid || "-"}</td>
                      <td style={tdStyle}>{r.codeshare || "-"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
    </>
  );
}
