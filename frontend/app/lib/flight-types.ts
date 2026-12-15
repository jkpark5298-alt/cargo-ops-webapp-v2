/** 화면 전반(홈 / 편명조회 / AFOCS SKD)에서 공유하는 편·스케줄 타입. */

export type FlightRow = {
  airline?: string;
  flightId?: string;
  flightNo?: string;
  departureCode?: string;
  departureName?: string;
  arrivalCode?: string;
  arrivalName?: string;
  scheduleDateTime?: string;
  estimatedDateTime?: string;
  formattedScheduleTime?: string;
  formattedEstimatedTime?: string;
  gatenumber?: string;
  terminalid?: string;
  masterflightid?: string;
  codeshare?: string;
  typeOfFlight?: string;
  remark?: string;
  status?: string;
  /** status 가 API 값이 아니라 시각이 지나 추정해 붙인 값인지(도착 지연/출발 등) */
  statusInferred?: boolean;
  delay?: boolean;
  canceled?: boolean;
  gateChanged?: boolean;
  sourceType?: string;
  fid?: string;
  afocsSkd?: string;
  hlnbr?: string;
  registrationNo?: string;
  aircraftRegNo?: string;
  /** 매뉴얼(또는 엑셀)로 등록번호를 바꾼 편 — 편명 뒤에 * 표시 */
  registrationNoEdited?: boolean;
  flightNoEdited?: boolean;
  /** '조회 제외 해제'에서 직접 포함시킨 편 — 도착·결항 확정이어도 Schedule Flight 추가·API 재조회 대상이 된다 */
  refreshExcludeReleased?: boolean;
  /** AFOCS SKD 입력으로 변경일시(예상 시각)를 AFOCS 기준으로 바꾼 편. 인천 API 값이 바뀌기 전까지 유지한다. */
  afocsTimeApplied?: boolean;
  /** 위 적용 직전 인천 API 의 예상 시각(원본). API 가 이 값과 달라지면 API 값을 따른다. */
  apiEstimatedDateTime?: string;
  apiFormattedEstimatedTime?: string;
};

export type MonitorRoom = {
  id: string;
  name: string;
  flightsInput: string;
  startDateTime: string;
  endDateTime: string;
  fixed: boolean;
  lastFetchedAt: string;
  rows: FlightRow[];
};

export type AircraftRegistrationRecord = {
  date: string;
  flight: string;
  departureCode: string;
  arrivalCode: string;
  registrationNo: string;
  updatedAt: string;
};
