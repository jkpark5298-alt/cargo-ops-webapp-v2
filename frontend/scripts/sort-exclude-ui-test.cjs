// 정렬(S/A) 선택 유지 + 편명 조회 화면 '조회 제외 수정' jsdom 시나리오 테스트
// 사용 (frontend 폴더에서): node scripts/sort-exclude-ui-test.cjs .
// jsdom 에서 홈 / 편명조회 화면을 실제로 렌더링(효과 포함)하고 화면·localStorage 를 확인한다.
const path = require("path");
const fs = require("fs");
const os = require("os");
const Module = require("module");

const frontend = path.resolve(process.argv[2]);
const outFile = process.argv[3];
const SP = __dirname;
const NM = process.env.NM || path.join(frontend, "node_modules");
const tsPath = path.join(NM, "typescript");
const ts = require(tsPath);
const { JSDOM } = require(path.join(NM, "jsdom"));

// 1) app 전체를 commonjs 로 변환
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "render-smoke-"));
(function walk(dir, rel) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name), r = path.join(rel, e.name);
    if (e.isDirectory()) { if (e.name === "node_modules" || e.name === ".next") continue; walk(p, r); continue; }
    if (!/\.(tsx?|css)$/.test(e.name) || e.name.endsWith(".d.ts")) continue;
    const dest = path.join(tmp, r);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    if (e.name.endsWith(".css")) { fs.writeFileSync(dest.replace(/\.css$/, ".css.js"), "module.exports={}"); continue; }
    const src = fs.readFileSync(p, "utf8");
    const js = ts.transpileModule(src, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText;
    fs.writeFileSync(dest.replace(/\.tsx?$/, ".js"), js);
  }
})(path.join(frontend, "app"), "app");

// 2) 모듈 해석: node_modules 는 frontend 에서, next/navigation 은 목
process.env.NODE_PATH = NM;
Module._initPaths();
const navMock = path.join(tmp, "next-navigation-mock.js");
const pushed = [];
fs.writeFileSync(navMock, `module.exports={useRouter:()=>({push:(u)=>global.__pushed.push(u),replace:()=>{},back:()=>{},prefetch:()=>{},refresh:()=>{}}),usePathname:()=>"/",useSearchParams:()=>new URLSearchParams(),useParams:()=>({})};`);
global.__pushed = pushed;
const origResolve = Module._resolveFilename;
Module._resolveFilename = function (request, parent, ...rest) {
  if (request === "next/navigation") return navMock;
  return origResolve.call(this, request, parent, ...rest);
};

// 3) jsdom 환경
const dom = new JSDOM("<!doctype html><html><body><div id='root'></div></body></html>", { url: "https://cargo-ops-webapp-v2.vercel.app/", pretendToBeVisual: true });
const w = dom.window;
global.window = w; global.document = w.document; global.navigator = w.navigator;
for (const k of ["HTMLElement", "HTMLInputElement", "Node", "Event", "MouseEvent", "KeyboardEvent", "File", "FileReader", "Image", "URL", "URLSearchParams", "CustomEvent", "getComputedStyle", "requestAnimationFrame", "cancelAnimationFrame", "localStorage", "sessionStorage", "matchMedia"]) {
  try { if (w[k] !== undefined) global[k] = w[k]; } catch {}
}
global.IS_REACT_ACT_ENVIRONMENT = true;
w.matchMedia = w.matchMedia || (() => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }));
global.matchMedia = w.matchMedia;
w.scrollTo = () => {}; w.open = () => null;
global.Notification = w.Notification = { permission: "default", requestPermission: async () => "default" };


// ===== 공통: fetch 목 · 화면 도우미 =====
const calls = [];
const mkRow = (f, dep, arr, t, remark = "") => {
  const fmt = t.replace(/(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})/, "$1/$2/$3 $4:$5");
  return { flightId: f, flightNo: f, departureCode: dep, arrivalCode: arr, scheduleDateTime: t, estimatedDateTime: t, formattedScheduleTime: fmt, formattedEstimatedTime: fmt, gatenumber: "621", remark, sourceType: dep === "ICN" ? "departure" : "arrival", registrationNo: "HL7000", afocsSkd: "11. 06. 19:35" };
};
// KJ971 은 API 비고가 '도착'이라 자동으로 조회 제외되는 편
const ROWS = [mkRow("KJ970", "HKG", "ICN", "202611061935"), mkRow("KJ987", "ICN", "PVG", "202611062025"), mkRow("KJ971", "HKG", "ICN", "202611062250", "도착")];
let afocsOverride = {};
const mkRoom = () => ({ id: "latest", name: "2026.11.06 Schedule Flight", flightsInput: ROWS.map((r) => r.flightNo).join(", "), fixed: true, startDateTime: "2026-11-06T13:00", endDateTime: "2026-11-06T23:59", lastFetchedAt: "2026-11-06T09:00:00+09:00", rows: ROWS.map((r) => ({ ...r, ...(afocsOverride[r.flightNo] ? { afocsSkd: afocsOverride[r.flightNo] } : {}) })) });
global.fetch = w.fetch = async (url, init) => {
  const u = String(url).replace(/^https?:\/\/[^/]+/, "");
  const method = (init && init.method) || "GET";
  calls.push(method + " " + u);
  const j = (o, ok = true) => ({ ok, status: ok ? 200 : 500, json: async () => o, text: async () => JSON.stringify(o) });
  if (/\/flights\/latest-schedule/.test(u)) return method === "POST" ? j({ success: true, room: JSON.parse(init.body).room }) : j({ success: true, room: mkRoom() });
  if (/\/flights\/schedule-slots/.test(u)) return j({ success: true, active: { slot: "active", name: "x", room: mkRoom(), savedAt: "x" }, archive: null, linkedSlot: "active", rotated: false });
  if (/aircraft-registrations/.test(u)) return j({ success: true, records: [] });
  if (/notion\/daily-records\?date=/.test(u)) return j({ success: true, found: false });
  if (/daily-report-text/.test(u)) return j({ success: true, report: null });
  if (/\/flights\/?$/.test(u) && method === "POST") {
    const want = JSON.parse(init.body).flights || [];
    return j({ success: true, data: ROWS.filter((r) => want.includes(r.flightNo)).map((r) => ({ ...r })), count: want.length });
  }
  return j({ success: true, items: [], data: [], count: 0 });
};

const errors = [];
console.error = (...a) => { errors.push(a.map((x) => (x instanceof Error ? x.stack.split("\n")[0] : String(x))).join(" ").slice(0, 300)); };
process.on("unhandledRejection", (e) => errors.push("unhandledRejection: " + (e && e.message)));

const React = require("react");
const { createRoot } = require("react-dom/client");
const { act } = require("react");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const settle = async (n = 5) => { for (let i = 0; i < n; i++) await act(async () => { await sleep(150); }); };

function setNativeValue(el, value) {
  const proto = el.tagName === "TEXTAREA" ? w.HTMLTextAreaElement.prototype : w.HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
  el.dispatchEvent(new w.Event("input", { bubbles: true }));
  el.dispatchEvent(new w.Event("change", { bubbles: true }));
}
const buttonByText = (c, label) => [...c.querySelectorAll("button")].find((x) => x.textContent.trim() === label);
const click = async (c, label) => {
  const b = buttonByText(c, label);
  if (!b) { console.log("   (버튼 없음: " + label + ")"); return false; }
  await act(async () => { b.dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true })); });
  await settle();
  return true;
};
const text = (c) => c.textContent.replace(/\s+/g, " ");

w.confirm = global.confirm = () => true;
w.alert = () => {};
let pass = 0;
const check = (name, ok, detail) => { if (ok) { pass++; console.log("OK  ", name); } else { console.log("FAIL", name, detail === undefined ? "" : detail); process.exitCode = 1; } };

async function mount(file, { clear = true, seedRooms = true } = {}) {
  calls.length = 0; errors.length = 0;
  if (clear) w.localStorage.clear();
  if (seedRooms && !w.localStorage.getItem("cargo_ops_monitor_rooms_v6")) w.localStorage.setItem("cargo_ops_monitor_rooms_v6", JSON.stringify([mkRoom()]));
  const container = w.document.createElement("div");
  w.document.body.innerHTML = ""; w.document.body.appendChild(container);
  const Page = require(path.join(tmp, file)).default;
  const root = createRoot(container);
  await act(async () => { root.render(React.createElement(Page)); });
  await settle(10);
  return { container, root };
}
const unmount = async (r) => { await act(async () => { r.root.unmount(); }); };

const SORT_KEY = "cargo_ops_schedule_sort_mode_v1";
// 정렬 원형 버튼(S/A)의 켜짐 표시: 켜지면 파란 테두리(#60a5fa)가 붙는다
const isOn = (c, label) => { const b = buttonByText(c, label); return Boolean(b) && /60a5fa|96,\s*165,\s*250/i.test(b.getAttribute("style") || ""); };

(async () => {
  // ───────────── 1) 홈 Schedule Flight 정렬 S/A 선택 유지 ─────────────
  let r = await mount("app/page.js");
  check("준비: 홈에 정렬 S·A 버튼이 보임", Boolean(buttonByText(r.container, "S")) && Boolean(buttonByText(r.container, "A")));
  check("처음에는 S·A 모두 꺼져 있음", !isOn(r.container, "S") && !isOn(r.container, "A"));
  await click(r.container, "S");
  check("S 선택 → 켜짐 + 이 기기에 저장", isOn(r.container, "S") && !isOn(r.container, "A") && w.localStorage.getItem(SORT_KEY) === "schedule", [isOn(r.container, "S"), w.localStorage.getItem(SORT_KEY)]);
  await unmount(r);

  r = await mount("app/page.js", { clear: false });
  check("화면을 다시 열어도 S 선택이 유지됨", isOn(r.container, "S") && !isOn(r.container, "A"), [isOn(r.container, "S"), isOn(r.container, "A")]);
  await click(r.container, "A");
  check("A 를 누르면 A 로 바뀌고 S 는 꺼짐(저장값도 A)", isOn(r.container, "A") && !isOn(r.container, "S") && w.localStorage.getItem(SORT_KEY) === "afocs");
  await unmount(r);

  r = await mount("app/page.js", { clear: false });
  check("다시 열어도 A 선택 유지", isOn(r.container, "A") && !isOn(r.container, "S"));
  await click(r.container, "A");
  check("같은 A 를 한 번 더 누르면 해제(저장값 삭제)", !isOn(r.container, "A") && !isOn(r.container, "S") && w.localStorage.getItem(SORT_KEY) === null, w.localStorage.getItem(SORT_KEY));
  await unmount(r);

  r = await mount("app/page.js", { clear: false });
  check("해제한 뒤에는 다시 열어도 꺼져 있음", !isOn(r.container, "S") && !isOn(r.container, "A"));
  await unmount(r);

  // ───────────── 1-1) 카드 번호(①②) + 홀/짝 보기 ─────────────
  const PARITY_KEY = "cargo_ops_schedule_parity_filter_v1";
  w.localStorage.clear();
  r = await mount("app/page.js");
  const nums = () => [...r.container.querySelectorAll("[data-order-number]")].map((n) => n.textContent.trim());
  const cardFlights = () => [...r.container.querySelectorAll("[data-order-number]")].map((n) => n.parentElement.textContent.replace(/\s+/g, ""));
  check("진행 중 카드에 ①② 번호가 편명 앞에 붙음", nums().join("") === "①②" && /^①KJ970/.test(cardFlights()[0]) && /^②KJ987/.test(cardFlights()[1]), cardFlights());
  check("홀·짝 버튼이 보이고 처음에는 꺼져 있음", Boolean(buttonByText(r.container, "홀")) && Boolean(buttonByText(r.container, "짝")) && !isOn(r.container, "홀") && !isOn(r.container, "짝"));
  await click(r.container, "홀");
  check("홀 선택 → ① 카드(KJ970)만 보이고 저장됨", nums().join("") === "①" && isOn(r.container, "홀") && w.localStorage.getItem(PARITY_KEY) === "odd", [nums(), w.localStorage.getItem(PARITY_KEY)]);
  await click(r.container, "짝");
  check("짝 선택 → ② 카드(KJ987)만 보이고 번호는 ② 그대로", nums().join("") === "②" && /KJ987/.test(cardFlights()[0]) && isOn(r.container, "짝") && !isOn(r.container, "홀") && w.localStorage.getItem(PARITY_KEY) === "even", [nums(), cardFlights()]);
  await unmount(r);
  r = await mount("app/page.js", { clear: false });
  check("다시 열어도 짝 선택이 유지됨", nums().join("") === "②" && isOn(r.container, "짝"), nums());
  await click(r.container, "짝");
  check("같은 짝을 한 번 더 누르면 해제되어 전체 표시(저장값 삭제)", nums().join("") === "①②" && w.localStorage.getItem(PARITY_KEY) === null, [nums(), w.localStorage.getItem(PARITY_KEY)]);
  await unmount(r);

  // ───────────── 1-2) AFOCS 와 변경일시가 30분 이상 다르면 빨간 √ ─────────────
  afocsOverride = { KJ970: "11. 06. 15:35", KJ987: "11. 06. 20:00" }; // KJ970: 4시간 차이, KJ987: 25분 차이
  w.localStorage.clear();
  r = await mount("app/page.js");
  const gapMarks = [...r.container.querySelectorAll('[data-afocs-gap="alert"]')];
  check("30분 이상 차이 나는 편(KJ970)에만 빨간 √ 표시", gapMarks.length === 1 && /√/.test(gapMarks[0].textContent) && /ef4444|239,\s*68,\s*68/i.test(gapMarks[0].getAttribute("style") || ""), gapMarks.length);
  const markCard = gapMarks[0] && gapMarks[0].closest("div[style*='border']");
  check("√ 는 KJ970 카드 안에 있고 KJ987 카드에는 없음", Boolean(markCard) && /KJ970/.test(markCard.textContent) && !/KJ987/.test(markCard.textContent), markCard && markCard.textContent.slice(0, 60));
  await unmount(r);
  afocsOverride = {};
  w.localStorage.clear();

  // ───────────── 2) 편명 조회 및 저장: 조회 제외 해제 ─────────────
  r = await mount("app/flights/page.js");
  await click(r.container, "편명 직접 조회");
  const input = r.container.querySelector('input[placeholder*="예: 247"], textarea[placeholder*="예: 247"]');
  check("준비: 편명 입력칸 있음", Boolean(input));
  await act(async () => { setNativeValue(input, "970, 987, 971"); });
  await click(r.container, "편명 조회");

  const headers = () => [...r.container.querySelectorAll("th")].map((t) => t.textContent.trim());
  const rowOf = (flight) => [...r.container.querySelectorAll("tbody tr")].find((tr) => tr.textContent.includes(flight));
  const exBox = (flight) => r.container.querySelector(`input[aria-label="${flight} 조회 제외 해제"]`);
  const saveLabel = () => [...r.container.querySelectorAll("button")].map((b) => b.textContent.trim()).find((t) => /NOW FLT 저장|카드에 저장|저장할 항공편/.test(t));

  check("조회 결과 3편이 표에 보임", ["KJ970", "KJ987", "KJ971"].every((f) => rowOf(f)), headers());
  check("'조회 제외 해제' 버튼이 보이고 처음에는 제외 해제 열이 없음", Boolean(buttonByText(r.container, "조회 제외 해제")) && !headers().includes("제외 해제"), headers());
  check("처음 선택: 도착 확정(KJ971) 제외 2건", saveLabel() === "선택 2건 NOW FLT 저장", saveLabel());
  check("KJ971 은 '조회 제외 / 도착 확정'으로 자동 제외 표시", /조회 제외\s*도착 확정/.test(rowOf("KJ971").textContent), rowOf("KJ971").textContent.slice(0, 80));

  await click(r.container, "조회 제외 해제");
  check("버튼을 누르면 ON 표시 + '제외 해제' 열이 나타남", Boolean(buttonByText(r.container, "조회 제외 해제 ON")) && headers().includes("제외 해제"), headers());
  check("자동 제외가 아닌 KJ970·KJ987 에는 해제 체크칸이 없음", !exBox("KJ970") && !exBox("KJ987"), [!!exBox("KJ970"), !!exBox("KJ987")]);
  check("자동 제외(KJ971)에는 해제 체크칸이 있고 처음에는 체크 해제 상태", Boolean(exBox("KJ971")) && !exBox("KJ971").checked, !!exBox("KJ971"));
  const selBox = () => rowOf("KJ971").querySelector("input[type=checkbox]");
  check("제외 상태의 KJ971 '선택' 체크는 막혀 있음", selBox().disabled && !selBox().checked);

  await act(async () => { exBox("KJ971").click(); });
  await settle();
  check("KJ971 해제 체크 → 조회 제외 표시가 사라지고 선택 3건으로 늘어남", exBox("KJ971").checked && !/조회 제외/.test(rowOf("KJ971").querySelector("td").textContent) && saveLabel() === "선택 3건 NOW FLT 저장", [saveLabel(), rowOf("KJ971").textContent.slice(0, 60)]);
  check("포함된 KJ971 '선택' 체크는 켜져 있고 조작 가능", !selBox().disabled && selBox().checked);

  await click(r.container, "조회 제외 해제 ON");
  check("해제 모드를 꺼도 KJ971 은 계속 포함(열만 숨김)", !headers().includes("제외 해제") && saveLabel() === "선택 3건 NOW FLT 저장", [headers(), saveLabel()]);

  await click(r.container, "조회 제외 해제");
  await act(async () => { exBox("KJ971").click(); });
  await settle();
  check("체크를 다시 풀면 제외로 복귀하고 선택 2건", !exBox("KJ971").checked && saveLabel() === "선택 2건 NOW FLT 저장" && /조회 제외\s*도착 확정/.test(rowOf("KJ971").textContent), saveLabel());

  // 해제한 상태로 저장하면 제외했던 KJ971 도 Schedule Flight 에 저장되고, 해제 표시가 서버로 간다
  await act(async () => { exBox("KJ971").click(); });
  await settle();
  const sentBodies = [];
  const origFetch = global.fetch;
  global.fetch = w.fetch = async (url, init) => { if (init && init.method === "POST" && /latest-schedule|schedule-slots/.test(String(url)) && init.body) sentBodies.push(String(init.body)); return origFetch(url, init); };
  await click(r.container, "선택 3건 NOW FLT 저장");
  await settle(8);
  global.fetch = w.fetch = origFetch;
  const sentRoom = (() => { try { return JSON.parse(sentBodies[0]).room; } catch { return null; } })();
  const sentFlights = sentRoom ? sentRoom.rows.map((x) => x.flightNo).sort().join(",") : "";
  check("저장된 Schedule Flight 에 해제한 KJ971 이 포함됨(KJ970,KJ971,KJ987)", sentFlights === "KJ970,KJ971,KJ987", sentFlights);
  check("KJ971 행에 refreshExcludeReleased 가 실려 서버 자동 확인에서도 제외되지 않음", Boolean(sentRoom) && sentRoom.rows.some((x) => x.flightNo === "KJ971" && x.refreshExcludeReleased === true), sentBodies[0] && sentBodies[0].slice(0, 200));

  await unmount(r);

  check("화면 오류 없음", errors.length === 0, [...new Set(errors)].slice(0, 3));
  console.log("\n" + pass + "개 통과");
  process.exit(process.exitCode || 0);
})();
