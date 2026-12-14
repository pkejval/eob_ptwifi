/* EOB PT-WIFI program card: edits weekly heating programs (1-9) and the hot-water program (10).
 * Mouse-first: drag the top edge of a block to change the temperature, drag its side to move the time,
 * double-click the chart to add a point. Talks to the integration through the eob_ptwifi.get_program /
 * set_program services. No dependencies. */

const DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
const MAX_SLOTS = 6;
const MAX_WINDOWS = 3;
const TUV_ID = 10;
const SNAP_MIN = 10; // heating programs switch in 10 minute steps

const TEXT = {
  en: {
    program: "Program", active: "active", hotWater: "Hot water", name: "Name",
    add: "Add", save: "Save to thermostat", reload: "Reload", unsaved: "Unsaved changes",
    saved: "Saved and verified on the thermostat.", loading: "Loading…", copyTo: "Copy this day to",
    copy: "Copy", discard: "Discard unsaved changes?", from: "From", to: "To", time: "Time",
    remove: "Remove", table: "Table view", selected: "Selected", none: "Click a block to select it.",
    hintHeat: "Drag the top edge of a block to change the temperature, drag a vertical line to move the time, double-click the chart to add a switch point.",
    hintTuv: "Drag the top edge to change the temperature, drag the sides to change start and end, double-click an empty hour to add a window.",
    noEntries: "No switch points; double-click the chart to add one.",
    days: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    pickEntity: "Select the thermostat entity in the card editor.",
  },
  cs: {
    program: "Program", active: "aktivní", hotWater: "Teplá voda", name: "Název",
    add: "Přidat", save: "Uložit do termostatu", reload: "Načíst znovu", unsaved: "Neuložené změny",
    saved: "Uloženo a ověřeno na termostatu.", loading: "Načítám…", copyTo: "Zkopírovat tento den do",
    copy: "Kopírovat", discard: "Zahodit neuložené změny?", from: "Od", to: "Do", time: "Čas",
    remove: "Odebrat", table: "Tabulka", selected: "Vybráno", none: "Kliknutím vyberte blok.",
    hintHeat: "Tažením horní hrany bloku měníte teplotu, tažením svislé čáry čas, dvojklikem do grafu přidáte přepnutí.",
    hintTuv: "Tažením horní hrany měníte teplotu, tažením boků začátek a konec, dvojklikem na volnou hodinu přidáte okno.",
    noEntries: "Žádná přepnutí; dvojklikem do grafu přidáte první.",
    days: ["Po", "Út", "St", "Čt", "Pá", "So", "Ne"],
    pickEntity: "V editoru karty vyberte entitu termostatu.",
  },
};

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const toMin = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return h * 60 + m; };
const fmt = (min) => `${String(Math.floor(min / 60)).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}`;
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const snap = (v, step) => Math.round(v / step) * step;
const num = (v) => Math.round(v * 10) / 10;

class EobPtwifiProgramCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._s = { program: null, day: 0, data: null, dirty: false, busy: false, error: null, info: null, sel: null, tip: "", copyOpen: false, copySel: new Set() };
    this._drag = null;
  }

  static getConfigElement() { return document.createElement("eob-ptwifi-program-card-editor"); }
  static getStubConfig(_hass, entities) {
    return { entity: (entities || []).find((e) => e.startsWith("climate.")) || "", hot_water: true };
  }

  setConfig(config) {
    if (!config || !config.entity) throw new Error("entity is required");
    this._config = { hot_water: true, ...config };
    this._render();
    if (this._hass && this._s.data === null && !this._s.busy) this._load(this._s.program ?? 1);
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    this._lang = (hass.language || "en").startsWith("cs") ? "cs" : "en";
    if (first && this._config) this._load(1);
    else if (this._config && this._s.data) this._refreshActiveMarker();
  }

  getCardSize() { return 9; }
  get _t() { return TEXT[this._lang || "en"]; }
  get _isTuv() { return this._s.program === TUV_ID; }
  get _entity() { return this._hass?.states?.[this._config.entity]; }
  get _slots() { return this._s.data.days[DAYS[this._s.day]]; }
  get _limits() {
    const a = this._entity?.attributes || {};
    return this._isTuv ? { min: 10, max: 65, step: 1 } : { min: a.min_temp ?? 5, max: a.max_temp ?? 35, step: 0.5 };
  }

  // ---- service calls -------------------------------------------------------

  async _load(program) {
    const s = this._s;
    s.program = program; s.busy = true; s.error = null; s.info = null; s.dirty = false; s.sel = null;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "call_service", domain: "eob_ptwifi", service: "get_program",
        service_data: { program }, target: { entity_id: this._config.entity }, return_response: true,
      });
      const r = res?.response;
      const data = r?.[this._config.entity] ?? r;
      if (!data || !data.monday) throw new Error("Unexpected response");
      s.data = { id: data.program, type: data.type, name: data.name || "", days: Object.fromEntries(DAYS.map((d) => [d, structuredClone(data[d] || [])])) };
      for (const d of DAYS) this._sort(s.data.days[d]);
    } catch (err) {
      s.data = null; s.error = err.message || String(err);
    }
    s.busy = false;
    this._render();
  }

  async _save() {
    const s = this._s;
    s.busy = true; s.error = null; s.info = null;
    this._render();
    const payload = { program: s.program, name: s.data.name };
    for (const d of DAYS) payload[d] = s.data.days[d].map((e) => ({ ...e, temperature: Number(e.temperature) }));
    try {
      await this._hass.callService("eob_ptwifi", "set_program", payload, { entity_id: this._config.entity });
      s.busy = false; s.dirty = false;
      await this._load(s.program);
      s.info = this._t.saved;
    } catch (err) {
      s.busy = false; s.error = err.message || String(err);
    }
    this._render();
  }

  // ---- model helpers -------------------------------------------------------

  _sort(slots) {
    slots.sort(this._isTuvList(slots) ? (a, b) => a.start_hour - b.start_hour : (a, b) => toMin(a.time) - toMin(b.time));
  }
  _isTuvList(slots) { return slots.length ? "start_hour" in slots[0] : this._isTuv; }

  _dirty() { this._s.dirty = true; this._s.info = null; this._renderChart(); this._renderFooter(); }

  _color(temp) {
    const { min, max } = this._limits;
    const f = clamp((temp - min) / Math.max(1, max - min), 0, 1);
    return `hsl(${Math.round(220 - f * 220)} 70% 52%)`;
  }

  /** Blocks for the selected day: {i, from, to, temp, carried?} (minutes). `i` indexes the slot array. */
  _blocks() {
    const slots = this._slots;
    if (this._isTuv) return slots.map((w, i) => ({ i, from: w.start_hour * 60, to: w.end_hour * 60, temp: Number(w.temperature) }));
    const out = [];
    if (slots.length && toMin(slots[0].time) > 0) {
      const prev = this._s.data.days[DAYS[(this._s.day + 6) % 7]].at(-1);
      if (prev) out.push({ i: -1, from: 0, to: toMin(slots[0].time), temp: Number(prev.temperature), carried: true });
    }
    slots.forEach((e, i) => out.push({ i, from: toMin(e.time), to: i + 1 < slots.length ? toMin(slots[i + 1].time) : 1440, temp: Number(e.temperature) }));
    return out;
  }

  _yFrac(temp) { const { min, max } = this._limits; return 0.1 + 0.9 * clamp((temp - min) / Math.max(1, max - min), 0, 1); }
  _tempAt(clientY, rect) {
    const { min, max, step } = this._limits;
    const frac = 1 - (clientY - rect.top) / rect.height;
    return clamp(snap(min + ((frac - 0.1) / 0.9) * (max - min), step), min, max);
  }

  // ---- rendering -----------------------------------------------------------

  _render() {
    const t = this._t, s = this._s;
    if (!this._config.entity) { this.shadowRoot.innerHTML = `<ha-card><div class="pad">${esc(t.pickEntity)}</div></ha-card>`; return; }
    const ids = [...Array(9).keys()].map((i) => i + 1).concat(this._config.hot_water ? [TUV_ID] : []);
    const active = this._entity?.attributes?.program;
    const opts = ids.map((id) => `<option value="${id}" ${id === s.program ? "selected" : ""}>${id === TUV_ID ? esc(t.hotWater) : `${esc(t.program)} ${id}`}${id === active ? ` (${esc(t.active)})` : ""}</option>`).join("");
    const tabs = DAYS.map((_, i) => `<button class="tab ${i === s.day ? "on" : ""}" data-day="${i}">${esc(t.days[i])}</button>`).join("");
    this.shadowRoot.innerHTML = `${this._style()}<ha-card><div class="pad">
      <div class="row head">
        <label>${esc(t.program)} <select id="prog" ${s.busy ? "disabled" : ""}>${opts}</select></label>
        ${s.data ? `<label class="grow">${esc(t.name)} <input id="name" maxlength="16" value="${esc(s.data.name)}"></label>` : ""}
      </div>
      ${s.busy && !s.data ? `<div class="msg">${esc(t.loading)}</div>` : ""}
      ${s.data ? `<div class="tabs">${tabs}</div>
        <div id="chart" class="chart"></div><div id="ticks" class="ticks"></div>
        <div class="hint">${esc(this._isTuv ? t.hintTuv : t.hintHeat)}</div>
        <div id="panel"></div>
        <details id="table" ${s.tableOpen ? "open" : ""}><summary>${esc(t.table)}</summary><div id="rows"></div></details>
        <div id="copy"></div>` : ""}
      <div id="footer"></div>
    </div></ha-card>`;
    if (s.data) { this._renderChart(); this._renderRows(); this._renderCopy(); }
    this._renderFooter();
    this._bind();
  }

  _refreshActiveMarker() {
    const opt = this.shadowRoot.querySelector(`#prog option[value="${this._entity?.attributes?.program}"]`);
    if (!opt) return;
    this.shadowRoot.querySelectorAll("#prog option").forEach((o) => { o.textContent = o.textContent.replace(/ \(.*\)$/, ""); });
    opt.textContent += ` (${this._t.active})`;
  }

  _renderChart() {
    const chart = this.shadowRoot.getElementById("chart");
    if (!chart) return;
    const s = this._s, { min, max, step } = this._limits;
    const gridStep = this._isTuv ? 10 : 5;
    let grid = "";
    for (let v = Math.ceil(min / gridStep) * gridStep; v <= max; v += gridStep) {
      grid += `<div class="gl" style="bottom:${this._yFrac(v) * 100}%"><span>${v}°</span></div>`;
    }
    const blocks = this._blocks().map((b) => {
      const left = (b.from / 1440) * 100, width = ((b.to - b.from) / 1440) * 100, h = this._yFrac(b.temp) * 100;
      const sel = b.i === s.sel && !b.carried;
      const handles = b.carried ? "" : (this._isTuv
        ? `<div class="hx l" data-drag="start" data-i="${b.i}"></div><div class="hx r" data-drag="end" data-i="${b.i}"></div>`
        : `<div class="hx l" data-drag="time" data-i="${b.i}"></div>`);
      return `<div class="seg ${b.carried ? "carried" : ""} ${sel ? "sel" : ""}" data-i="${b.i}" style="left:${left}%;width:${width}%;height:${h}%;background:${this._color(b.temp)}">
        <div class="hy" ${b.carried ? "" : `data-drag="temp" data-i="${b.i}"`}></div>${handles}
        <span class="lbl">${width > 6 ? `${num(b.temp)}°` : ""}</span></div>`;
    }).join("");
    chart.innerHTML = `${grid}${blocks}<div class="tip" style="display:${s.tip ? "block" : "none"}">${esc(s.tip)}</div>${this._slots.length ? "" : `<div class="empty">${esc(this._t.noEntries)}</div>`}`;
    const ticks = this.shadowRoot.getElementById("ticks");
    ticks.innerHTML = [0, 3, 6, 9, 12, 15, 18, 21, 24].map((h) => `<span style="left:${(h / 24) * 100}%">${h}</span>`).join("");
    this._renderPanel();
  }

  _renderPanel() {
    const el = this.shadowRoot.getElementById("panel");
    if (!el) return;
    const t = this._t, s = this._s, { min, max, step } = this._limits;
    const e = s.sel !== null ? this._slots[s.sel] : null;
    if (!e) { el.innerHTML = `<div class="msg">${esc(t.none)}</div>`; return; }
    const hours = (from, to, sel) => Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => `<option value="${h}" ${h === sel ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("");
    const when = this._isTuv
      ? `<label>${esc(t.from)} <select data-p="start_hour">${hours(0, 23, e.start_hour)}</select></label><label>${esc(t.to)} <select data-p="end_hour">${hours(1, 24, e.end_hour)}</select></label>`
      : `<label>${esc(t.time)} <input type="time" step="600" data-p="time" value="${esc(e.time)}"></label>`;
    el.innerHTML = `<div class="row panel">${when}
      <button class="icon" data-step="-1" ${e.temperature <= min ? "disabled" : ""}>−</button>
      <b class="temp">${num(e.temperature)} °C</b>
      <button class="icon" data-step="1" ${e.temperature >= max ? "disabled" : ""}>+</button>
      <button class="danger" data-del="1">${esc(t.remove)}</button></div>`;
  }

  _renderRows() {
    const el = this.shadowRoot.getElementById("rows");
    if (!el) return;
    const t = this._t, { min, max, step } = this._limits, slots = this._slots;
    const hours = (from, to, sel) => Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => `<option value="${h}" ${h === sel ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("");
    const html = slots.map((w, i) => this._isTuv
      ? `<div class="row slot" data-i="${i}"><label>${esc(t.from)} <select data-f="start_hour">${hours(0, 23, w.start_hour)}</select></label>
         <label>${esc(t.to)} <select data-f="end_hour">${hours(1, 24, w.end_hour)}</select></label>
         <label>°C <input type="number" data-f="temperature" min="${min}" max="${max}" step="${step}" value="${esc(w.temperature)}"></label>
         <button class="icon" data-rm="${i}" title="${esc(t.remove)}">✕</button></div>`
      : `<div class="row slot" data-i="${i}"><label>${esc(t.time)} <input type="time" step="600" data-f="time" value="${esc(w.time)}"></label>
         <label>°C <input type="number" data-f="temperature" min="${min}" max="${max}" step="${step}" value="${esc(w.temperature)}"></label>
         <button class="icon" data-rm="${i}" title="${esc(t.remove)}">✕</button></div>`).join("");
    el.innerHTML = `${html}<button id="add">+ ${esc(t.add)}</button>`;
  }

  _renderCopy() {
    const el = this.shadowRoot.getElementById("copy");
    if (!el) return;
    const t = this._t, s = this._s;
    if (!s.copyOpen) { el.innerHTML = `<button id="copyOpen" class="link">${esc(t.copyTo)}…</button>`; return; }
    const chips = DAYS.map((_, i) => i === s.day ? "" : `<button class="tab ${s.copySel.has(i) ? "on" : ""}" data-copy="${i}">${esc(t.days[i])}</button>`).join("");
    el.innerHTML = `<div class="row">${esc(t.copyTo)}: ${chips} <button id="copyDo" ${s.copySel.size ? "" : "disabled"}>${esc(t.copy)}</button></div>`;
  }

  _renderFooter() {
    const el = this.shadowRoot.getElementById("footer");
    if (!el) return;
    const t = this._t, s = this._s;
    el.innerHTML = `${s.error ? `<div class="msg err">${esc(s.error)}</div>` : ""}${s.info ? `<div class="msg ok">${esc(s.info)}</div>` : ""}
      ${s.data ? `<div class="row foot"><span class="grow">${s.dirty ? esc(t.unsaved) : ""}</span>
      <button id="reload" ${s.busy ? "disabled" : ""}>${esc(t.reload)}</button>
      <button id="save" class="primary" ${s.busy || !s.dirty ? "disabled" : ""}>${esc(t.save)}</button></div>` : `<div class="row foot"><button id="reload">${esc(t.reload)}</button></div>`}`;
    el.querySelector("#save")?.addEventListener("click", () => this._save());
    el.querySelector("#reload")?.addEventListener("click", () => this._switchProgram(this._s.program));
  }

  _switchProgram(id) {
    if (this._s.dirty && !confirm(this._t.discard)) { this._render(); return; }
    this._s.copyOpen = false; this._s.copySel.clear();
    this._load(id);
  }

  // ---- editing -------------------------------------------------------------

  _limit() { return this._isTuv ? MAX_WINDOWS : MAX_SLOTS; }

  /** Add a point at `minute` of the day (heating) or the hour containing it (hot water). */
  _addAt(minute) {
    const slots = this._slots, { min, max } = this._limits;
    if (slots.length >= this._limit()) return;
    if (this._isTuv) {
      const h = Math.floor(minute / 60);
      if (slots.some((w) => h >= w.start_hour && h < w.end_hour)) return;
      const next = slots.filter((w) => w.start_hour > h).map((w) => w.start_hour);
      const end = Math.min(h + 2, next.length ? Math.min(...next) : 24);
      slots.push({ start_hour: h, end_hour: end, temperature: clamp(50, min, max) });
    } else {
      const m = clamp(snap(minute, SNAP_MIN), 0, 1430);
      if (slots.some((e) => toMin(e.time) === m)) return;
      const here = this._blocks().find((b) => m >= b.from && m < b.to);
      slots.push({ time: fmt(m), temperature: here ? here.temp : Math.round((min + max) / 2) });
    }
    this._sort(slots);
    this._s.sel = this._isTuv ? slots.findIndex((w) => w.start_hour === Math.floor(minute / 60)) : slots.findIndex((e) => e.time === fmt(clamp(snap(minute, SNAP_MIN), 0, 1430)));
    this._dirty(); this._renderRows();
  }

  _addAuto() {
    if (this._isTuv) {
      const free = [...Array(24).keys()].find((h) => !this._slots.some((w) => h >= w.start_hour && h < w.end_hour));
      if (free !== undefined) this._addAt(free * 60);
      return;
    }
    const longest = this._blocks().reduce((a, b) => (b.to - b.from > (a ? a.to - a.from : 0) ? b : a), null);
    this._addAt(longest ? (longest.from + longest.to) / 2 : 6 * 60);
  }

  _remove(i) {
    this._slots.splice(i, 1);
    this._s.sel = null;
    this._dirty(); this._renderRows();
  }

  _dragTo(e) {
    const d = this._drag, chart = this.shadowRoot.getElementById("chart"), rect = chart.getBoundingClientRect();
    const slots = this._slots, w = slots[d.i];
    if (!w) return;
    const minute = clamp(((e.clientX - rect.left) / rect.width) * 1440, 0, 1440);
    if (d.kind === "temp") {
      w.temperature = this._tempAt(e.clientY, rect);
      this._s.tip = `${num(w.temperature)} °C`;
    } else if (d.kind === "time") {
      const lo = d.i > 0 ? toMin(slots[d.i - 1].time) + SNAP_MIN : 0;
      const hi = d.i < slots.length - 1 ? toMin(slots[d.i + 1].time) - SNAP_MIN : 1430;
      w.time = fmt(clamp(snap(minute, SNAP_MIN), lo, hi));
      this._s.tip = `${w.time} · ${num(w.temperature)} °C`;
    } else if (d.kind === "start") {
      const lo = d.i > 0 ? slots[d.i - 1].end_hour : 0;
      w.start_hour = clamp(Math.round(minute / 60), lo, w.end_hour - 1);
      this._s.tip = `${String(w.start_hour).padStart(2, "0")}:00 – ${String(w.end_hour).padStart(2, "0")}:00`;
    } else if (d.kind === "end") {
      const hi = d.i < slots.length - 1 ? slots[d.i + 1].start_hour : 24;
      w.end_hour = clamp(Math.round(minute / 60), w.start_hour + 1, hi);
      this._s.tip = `${String(w.start_hour).padStart(2, "0")}:00 – ${String(w.end_hour).padStart(2, "0")}:00`;
    }
    this._s.dirty = true; this._s.info = null;
    this._renderChart();
  }

  // ---- events --------------------------------------------------------------

  _bind() {
    const root = this.shadowRoot, s = this._s;
    root.getElementById("prog")?.addEventListener("change", (e) => this._switchProgram(Number(e.target.value)));
    root.getElementById("name")?.addEventListener("change", (e) => { s.data.name = e.target.value; this._dirty(); });
    root.querySelectorAll(".tab[data-day]").forEach((b) => b.addEventListener("click", () => {
      s.day = Number(b.dataset.day); s.copySel.clear(); s.sel = null; s.error = null; this._render();
    }));

    const chart = root.getElementById("chart");
    chart?.addEventListener("pointerdown", (e) => {
      const h = e.target.closest("[data-drag]");
      const seg = e.target.closest(".seg:not(.carried)");
      if (h) {
        e.preventDefault();
        this._drag = { kind: h.dataset.drag, i: Number(h.dataset.i) };
        s.sel = this._drag.i;
        chart.setPointerCapture(e.pointerId);
        this._dragTo(e);
      } else {
        // Double-click is detected here: selecting a block re-renders the chart, which can
        // swallow the browser's own dblclick event.
        const now = performance.now(), last = this._lastDown;
        this._lastDown = { t: now, x: e.clientX, y: e.clientY };
        if (last && now - last.t < 450 && Math.hypot(e.clientX - last.x, e.clientY - last.y) < 8) {
          this._lastDown = null;
          const rect = chart.getBoundingClientRect();
          this._addAt(clamp(((e.clientX - rect.left) / rect.width) * 1440, 0, 1439));
        } else if (seg) {
          s.sel = Number(seg.dataset.i); this._renderChart();
        } else if (s.sel !== null) { s.sel = null; this._renderChart(); }
      }
    });
    chart?.addEventListener("pointermove", (e) => { if (this._drag) this._dragTo(e); });
    const end = () => {
      if (!this._drag) return;
      this._drag = null; s.tip = "";
      this._renderChart(); this._renderRows(); this._renderFooter();
    };
    chart?.addEventListener("pointerup", end);
    chart?.addEventListener("pointercancel", end);

    const panel = root.getElementById("panel");
    panel?.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b || s.sel === null) return;
      const w = this._slots[s.sel];
      if (b.dataset.del) { this._remove(s.sel); return; }
      if (b.dataset.step) {
        const { min, max, step } = this._limits;
        w.temperature = clamp(num(Number(w.temperature) + Number(b.dataset.step) * step), min, max);
        this._dirty(); this._renderRows();
      }
    });
    panel?.addEventListener("change", (e) => {
      const f = e.target.dataset.p;
      if (!f || s.sel === null) return;
      this._applyField(s.sel, f, e.target.value);
    });

    const rows = root.getElementById("rows");
    root.getElementById("table")?.addEventListener("toggle", (e) => { s.tableOpen = e.target.open; });
    rows?.addEventListener("change", (e) => {
      const f = e.target.dataset.f, i = Number(e.target.closest(".slot")?.dataset.i);
      if (f && !Number.isNaN(i)) this._applyField(i, f, e.target.value);
    });
    rows?.addEventListener("click", (e) => {
      const rm = e.target.closest("[data-rm]");
      if (rm) { this._remove(Number(rm.dataset.rm)); return; }
      if (e.target.id === "add") this._addAuto();
    });

    root.getElementById("copy")?.addEventListener("click", (e) => {
      if (e.target.id === "copyOpen") { s.copyOpen = true; this._renderCopy(); return; }
      const chip = e.target.closest("[data-copy]");
      if (chip) { const i = Number(chip.dataset.copy); s.copySel.has(i) ? s.copySel.delete(i) : s.copySel.add(i); this._renderCopy(); return; }
      if (e.target.id === "copyDo") {
        for (const i of s.copySel) s.data.days[DAYS[i]] = structuredClone(this._slots);
        s.copySel.clear(); s.copyOpen = false; this._dirty(); this._renderCopy();
      }
    });
  }

  /** Set one field of slot `i` from a form control, keeping the list valid and ordered. */
  _applyField(i, field, raw) {
    const slots = this._slots, w = slots[i], before = { ...w };
    w[field] = field === "time" ? raw : Number(raw);
    let ok = true;
    if (this._isTuv) {
      ok = w.start_hour < w.end_hour && slots.every((o, j) => j === i || o.end_hour <= w.start_hour || o.start_hour >= w.end_hour);
    } else if (field === "time") {
      ok = slots.every((o, j) => j === i || o.time !== w.time);
    }
    if (!ok) { Object.assign(w, before); this._renderPanel(); this._renderRows(); return; }
    const picked = w;
    this._sort(slots);
    this._s.sel = slots.indexOf(picked);
    this._dirty(); this._renderRows();
  }

  _style() {
    return `<style>
      .pad{padding:16px} .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:6px 0}
      .head{justify-content:space-between} .grow{flex:1}
      label{display:flex;gap:6px;align-items:center;font-size:.9em;color:var(--secondary-text-color)}
      input,select{font:inherit;color:var(--primary-text-color);background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:6px;padding:6px 8px}
      input[type=number]{width:5.5em} .grow input{flex:1;min-width:6em}
      button{font:inherit;cursor:pointer;color:var(--primary-text-color);background:var(--secondary-background-color);border:1px solid var(--divider-color);border-radius:6px;padding:6px 12px}
      button:disabled{opacity:.5;cursor:default} button.primary{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:transparent}
      button.icon{padding:4px 12px;font-size:1.1em} button.link{background:none;border:none;color:var(--primary-color);padding:6px 0}
      button.danger{color:var(--error-color,#db4437)}
      .tabs{display:flex;gap:4px;margin:12px 0 8px} .tab{flex:1;padding:6px 0;text-align:center}
      .tab.on{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:transparent}
      .chart{position:relative;height:200px;margin-left:30px;border-left:1px solid var(--divider-color);border-bottom:1px solid var(--divider-color);background:var(--secondary-background-color);border-radius:0 6px 0 0;user-select:none;touch-action:none}
      .gl{position:absolute;left:0;right:0;border-top:1px dashed var(--divider-color);pointer-events:none}
      .gl span{position:absolute;left:-30px;top:-8px;width:26px;text-align:right;font-size:.7em;color:var(--secondary-text-color)}
      .seg{position:absolute;bottom:0;box-sizing:border-box;border-radius:4px 4px 0 0;opacity:.92;border-right:1px solid rgba(255,255,255,.6);cursor:pointer}
      .seg.carried{opacity:.45;cursor:default} .seg.sel{opacity:1;outline:2px solid var(--primary-text-color);outline-offset:-2px;z-index:2}
      .lbl{position:absolute;top:8px;left:0;right:0;text-align:center;color:#fff;font-size:.8em;font-weight:600;text-shadow:0 1px 2px #0006;pointer-events:none}
      .hy{position:absolute;top:-5px;left:0;right:0;height:12px;cursor:ns-resize;z-index:3}
      .hy:not([data-drag]){cursor:default}
      .seg:hover .hy[data-drag]::after,.seg.sel .hy::after{content:"";position:absolute;left:50%;top:4px;width:28px;height:4px;margin-left:-14px;border-radius:2px;background:#fff;box-shadow:0 0 2px #0008}
      .hx{position:absolute;top:0;bottom:0;width:14px;cursor:ew-resize;z-index:4}
      .hx.l{left:-7px} .hx.r{right:-7px}
      .seg:hover>.hx::after,.seg.sel>.hx::after{content:"";position:absolute;left:5px;top:50%;width:4px;height:26px;margin-top:-13px;border-radius:2px;background:#fff;box-shadow:0 0 2px #0008}
      .tip{position:absolute;top:6px;right:8px;padding:3px 8px;border-radius:6px;background:var(--primary-text-color);color:var(--card-background-color);font-size:.85em;pointer-events:none;z-index:9}
      .empty{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:var(--secondary-text-color);pointer-events:none}
      .ticks{position:relative;height:16px;margin-left:30px;font-size:.7em;color:var(--secondary-text-color)} .ticks span{position:absolute;transform:translateX(-50%)}
      .hint{font-size:.8em;color:var(--secondary-text-color);margin:2px 0 6px}
      .panel{padding:8px;border:1px solid var(--divider-color);border-radius:8px} .temp{min-width:4.5em;text-align:center}
      details{margin-top:8px} summary{cursor:pointer;color:var(--secondary-text-color);font-size:.9em}
      .msg{padding:8px 0;color:var(--secondary-text-color)} .err{color:var(--error-color)} .ok{color:var(--success-color,green)}
      .foot{margin-top:12px}
    </style>`;
  }
}

class EobPtwifiProgramCardEditor extends HTMLElement {
  setConfig(config) { this._config = config; this._build(); }
  set hass(hass) { this._hass = hass; if (this._form) this._form.hass = hass; }
  _build() {
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (s) => ({ entity: "Thermostat", hot_water: "Show hot-water program (10)" }[s.name] || s.name);
      this._form.addEventListener("value-changed", (e) =>
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: { ...this._config, ...e.detail.value } }, bubbles: true, composed: true })));
      this.appendChild(this._form);
    }
    this._form.schema = [
      { name: "entity", required: true, selector: { entity: { domain: "climate", integration: "eob_ptwifi" } } },
      { name: "hot_water", selector: { boolean: {} } },
    ];
    this._form.data = { hot_water: true, ...this._config };
    if (this._hass) this._form.hass = this._hass;
  }
}

customElements.define("eob-ptwifi-program-card", EobPtwifiProgramCard);
customElements.define("eob-ptwifi-program-card-editor", EobPtwifiProgramCardEditor);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "eob-ptwifi-program-card",
  name: "EOB PT-WIFI program",
  description: "Edit weekly heating programs and the hot-water program of an EOB PT-WIFI thermostat by dragging.",
});
