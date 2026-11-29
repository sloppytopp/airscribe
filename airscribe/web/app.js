"use strict";
// Text from files and from the air is only ever set with textContent.
const $ = (id) => document.getElementById(id);
const token = (() => {
  const fromUrl = location.hash.slice(1);
  try {
    if (fromUrl) sessionStorage.setItem("token", fromUrl);
    return fromUrl || sessionStorage.getItem("token") || "";
  } catch { return fromUrl; }
})();
if (location.hash) history.replaceState(null, "", location.pathname);

let info = null, state = null, drawn = -1, timer = null, boxes = [];
const unticked = new Set();

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) if (v !== undefined) node[k] = v;
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}
const url = (path, params = {}) => path + "?" + new URLSearchParams({ ...params, t: token });

async function api(path, body) {
  const options = { headers: { "X-Token": token } };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("AirScribe is not running any more. Start it again."); }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

function showError(message) {
  $("error").textContent = message || "";
  $("error").hidden = !message;
}

async function refresh() {
  clearTimeout(timer);
  try { state = await api("/api/status"); }
  catch (e) { showError(e.message); return; }
  $("progress").hidden = !state.busy;
  $("bar").style.width = `${Math.round(state.progress * 100)}%`;
  $("stage").textContent = state.busy ? `${state.stage}… ${Math.round(state.progress * 100)}%` : "";
  for (const id of ["openBtn", "decodeBtn", "applyBtn"]) $(id).disabled = state.busy;
  $("recordBtn").disabled = state.busy || !info.can_record;
  if (state.version !== drawn) {
    drawn = state.version;
    showError(state.error);
    render();
  }
  if (state.busy) timer = setTimeout(refresh, 400);
}

async function start(path, body) {
  showError("");
  try { await api(path, body); }
  catch (e) { showError(e.message); return false; }
  refresh();
  return true;
}

const mhz = (hz) => (hz / 1e6).toFixed(4);
function freqText(offset) {
  const c = state.recording.center_freq;
  return c === null ? `${(offset / 1000).toFixed(1)} kHz` : `${mhz(c + offset)} MHz`;
}

let shownPath = null;
function render() {
  const rec = state.recording;
  $("welcome").hidden = !!rec;
  $("work").hidden = !rec;
  if (!rec) return;
  const key = JSON.stringify([rec.path, rec.sample_rate, rec.center_freq, rec.format, rec.samples]);
  if (key !== shownPath) {
    shownPath = key;
    boxes = [];
    $("fileName").textContent = rec.name;
    $("length").textContent = `${rec.duration.toFixed(1)} seconds`;
    $("rate").value = rec.sample_rate / 1e6;
    $("freq").value = rec.center_freq === null ? "" : rec.center_freq / 1e6;
    $("fmt").value = rec.format;
    for (const [id, source] of [["rateFrom", "sample_rate"], ["freqFrom", "center_freq"], ["fmtFrom", "fmt"]]) {
      const from = rec.sources[source] || "";
      $(id).textContent = from === "you" ? "set by you" : from === "guess" ? "guess" : from && `from ${from}`;
      $(id).className = "tag" + (from === "guess" ? " guess" : "");
    }
    $("guessWarn").hidden = rec.sources.sample_rate !== "guess";
    $("notes").replaceChildren(...rec.notes.map((n) => el("li", { textContent: n })));
    $("applyBtn").hidden = true;
    $("fallImg").src = url("/api/waterfall", { v: state.version });
    const c = rec.center_freq;
    $("axis").replaceChildren(...[-0.5, -0.25, 0, 0.25, 0.5].map((f) => {
      const o = f * rec.sample_rate;
      return el("span", { textContent: c === null ? `${(o / 1000).toFixed(0)} kHz` : ((c + o) / 1e6).toFixed(3) });
    }));
  }
  renderDecoders();
  renderSignals();
  renderResults();
}

function renderDecoders() {
  $("decoders").replaceChildren(...info.decoders.map((d) => {
    const why = state.checks && state.checks[d.key];
    const input = el("input", { type: "checkbox", value: d.key, disabled: !!why, checked: !why && !unticked.has(d.key) });
    input.onchange = () => (input.checked ? unticked.delete(d.key) : unticked.add(d.key));
    return el("label", { className: "check" + (why ? " off" : "") }, input,
      el("span", {}, d.label, el("small", { textContent: why || d.hint, className: why ? "why" : "" })));
  }));
}

function drawBoxes(dragging) {
  const rec = state.recording;
  const make = (low, width, label, mine) => {
    const box = el("div", { className: "box" + (mine ? " mine" : "") }, el("span", { textContent: label }));
    box.style.left = `${(low / rec.sample_rate + 0.5) * 100}%`;
    box.style.width = `${(width / rec.sample_rate) * 100}%`;
    return box;
  };
  const all = state.signals.map((s) => make(s.low, s.width, s.id, false));
  boxes.forEach((b, i) => all.push(make(b.offset - b.width / 2, b.width, `Y${i + 1}`, true)));
  if (dragging) all.push(make(dragging.low, dragging.width, "", true));
  $("boxes").replaceChildren(...all);
}

function renderManual() {
  $("manual").replaceChildren(...boxes.map((b, i) => {
    const mode = el("select", { ariaLabel: "Listen as" }, ...[["wfm", "Broadcast FM"], ["nfm", "Narrow FM"],
      ["am", "AM"], ["usb", "Upper sideband"], ["lsb", "Lower sideband"]]
      .map(([value, textContent]) => el("option", { value, textContent })));
    mode.value = b.mode;
    mode.onchange = () => (b.mode = mode.value);
    const remove = el("button", { className: "small", textContent: "Remove" });
    remove.onclick = () => { boxes.splice(i, 1); drawBoxes(); renderManual(); };
    return el("div", { className: "manual" },
      el("strong", { textContent: `Y${i + 1}: ${freqText(b.offset)}, ${(b.width / 1000).toFixed(1)} kHz wide` }), mode, remove);
  }));
}

function table(node, columns, rows) {
  node.replaceChildren(el("tr", {}, ...columns.map((c) => el("th", { textContent: c }))),
    ...rows.map((r) => el("tr", {}, ...r.map((v) => el("td", { textContent: v })))));
  return node;
}

function renderSignals() {
  drawBoxes();
  renderManual();
  if (!state.signals.length) {
    $("signals").replaceChildren(el("tr", {}, el("td", { textContent:
      state.busy ? "" : "No signals stood out from the noise. You can still box an area yourself." })));
    return;
  }
  table($("signals"), ["#", "Frequency", "Width", "Strength", "Heard", "Likely type"], state.signals.map((s) =>
    [s.id, freqText(s.offset), `${(s.width / 1000).toFixed(1)} kHz`, `${s.snr_db} dB`,
      `${s.t_start.toFixed(1)} to ${s.t_end.toFixed(1)} s`, s.kind]));
}

function renderResults() {
  const session = state.session;
  $("resultsPanel").hidden = !session;
  if (!session) { $("results").replaceChildren(); return; }
  $("reportLink").href = url("/api/report");
  const cards = session.results.map((r) => {
    const card = el("div", { className: `card ${r.status}` },
      el("h4", {}, r.title, el("span", { className: `badge ${r.status}`, textContent: r.status })),
      el("p", { textContent: r.text }));
    for (const f of r.files) {
      const src = url("/api/file", { name: f.name, v: state.version, s: session.folder.length });
      if (f.kind === "audio") card.append(el("audio", { controls: true, preload: "metadata", src }));
      if (f.kind === "image") card.append(el("img", { className: "picture", src, alt: "Received picture" }));
    }
    if (r.table) card.append(el("div", { className: "scroll" }, table(el("table"), r.table.columns, r.table.rows)));
    return card;
  });
  if (!cards.length) cards.push(el("p", { textContent: "Nothing was decoded. The table below shows what was tried." }));
  $("results").replaceChildren(...cards, ...session.notes.map((n) => el("p", { className: "dim", textContent: n })));
  table($("tried"), ["Decoder", "Outcome", "Found", "Why"],
    session.tried.map((t) => [t.label, t.state, t.state === "ran" ? t.found : "", t.detail]));
  $("folder").textContent = `All files are saved in ${session.folder}`;
}

// ---- drawing a box on the waterfall
let anchor = null;
const fraction = (e) => {
  const r = $("fall").getBoundingClientRect();
  return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
};
const span = (e) => {
  const [a, b] = [anchor, fraction(e)].sort((x, y) => x - y);
  return { low: (a - 0.5) * state.recording.sample_rate, width: (b - a) * state.recording.sample_rate, part: b - a };
};
$("fall").onpointerdown = (e) => { anchor = fraction(e); $("fall").setPointerCapture(e.pointerId); };
$("fall").onpointermove = (e) => { if (anchor !== null) drawBoxes(span(e)); };
$("fall").onpointercancel = () => { anchor = null; drawBoxes(); };
$("fall").onpointerup = (e) => {
  if (anchor === null) return;
  const s = span(e);
  anchor = null;
  if (s.part > 0.004) boxes.push({ offset: s.low + s.width / 2, width: s.width, mode: s.width > 60000 ? "wfm" : "nfm" });
  drawBoxes();
  renderManual();
};

// ---- buttons
$("decodeBtn").onclick = () => {
  const enabled = [...$("decoders").querySelectorAll("input:checked")].map((i) => i.value);
  if (!enabled.length) return showError("Tick at least one box to decode.");
  start("/api/decode", { enabled, options: { audio_mode: $("audioMode").value,
    deemphasis: Number($("deemph").value), manual: boxes } });
};
for (const id of ["rate", "freq", "fmt"]) $(id).oninput = () => ($("applyBtn").hidden = false);
$("applyBtn").onclick = () => {
  const rec = state.recording, overrides = {};
  for (const [id, key] of [["rate", "sample_rate"], ["freq", "center_freq"], ["fmt", "fmt"]]) {
    const value = id === "fmt" ? $(id).value : $(id).value === "" ? null : Number($(id).value) * 1e6;
    const changed = id === "fmt" ? value !== rec.format : value !== null && Math.abs(value - rec[key]) > 0.5 || rec[key] === null && value !== null;
    if (value !== null && (changed || rec.sources[key] === "you")) overrides[key] = value;
  }
  shownPath = null;
  start("/api/open", { path: rec.path, overrides });
};

async function browse(dir) {
  let list;
  try { list = await api("/api/browse?" + new URLSearchParams({ dir })); }
  catch (e) { list = { dirs: [], files: [], error: e.message, dir, parent: dir }; }
  $("path").value = list.dir;
  $("browseError").textContent = list.error || "";
  $("browseError").hidden = !list.error;
  const row = (label, detail, folder, action) => {
    const b = el("button", { type: "button", className: folder ? "folder" : "" },
      el("span", { textContent: label }), el("span", { className: "dim", textContent: detail }));
    b.onclick = action;
    return b;
  };
  const size = (n) => n > 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.ceil(n / 1e3)} kB`;
  $("listing").replaceChildren(
    row("↑ Up one folder", "", true, () => browse(list.parent)),
    ...list.dirs.map((d) => row(`${d.name}/`, "", true, () => browse(d.path))),
    ...list.files.map((f) => row(f.name, size(f.size), false, () => openFile(f.path))),
    !list.files.length ? el("p", { className: "dim", textContent: "No recordings in this folder." }) : null);
}
async function openFile(path) {
  shownPath = null;
  if (await start("/api/open", { path })) {
    $("browser").close();
    try { localStorage.setItem("folder", path.slice(0, path.lastIndexOf("/")) || "/"); } catch { /* private window */ }
  }
}
$("openBtn").onclick = () => {
  let last = null;
  try { last = localStorage.getItem("folder"); } catch { /* private window */ }
  $("browser").showModal();
  browse(last || info.home);
};
$("pathForm").onsubmit = (e) => {
  e.preventDefault();
  const value = $("path").value.trim();
  if (/\.(cu8|cs8|cs16|cf32|cfile|fc32|bin|raw|dat|iq|wav|sigmf|sigmf-meta|sigmf-data)$/i.test(value)) openFile(value);
  else browse(value);
};

function fillPreset() {
  const p = info.presets[$("preset").value];
  $("rFreq").value = p.freq / 1e6;
  $("rSeconds").value = p.seconds;
  $("rRate").value = p.rate / 1e6;
  $("rOffset").checked = p.offset;
}
$("preset").onchange = fillPreset;
$("recordBtn").onclick = () => $("recorder").showModal();
$("recordForm").onsubmit = async (e) => {
  e.preventDefault();
  shownPath = null;
  const ok = await start("/api/record", { freq: Number($("rFreq").value) * 1e6, seconds: Number($("rSeconds").value),
    rate: Math.round(Number($("rRate").value) * 1e6), gain: $("rGain").value, offset: $("rOffset").checked });
  if (ok) $("recorder").close();
};
for (const b of document.querySelectorAll(".close")) b.onclick = () => b.closest("dialog").close();

(async () => {
  try { info = await api("/api/info"); }
  catch (e) { showError(e.message); return; }
  $("preset").replaceChildren(...info.presets.map((p, i) => el("option", { value: i, textContent: p.name })));
  fillPreset();
  if (!info.can_record) { $("recordBtn").disabled = true; $("recordBtn").title = "The program rtl_sdr is not installed."; }
  let seen = false;
  try { seen = !!localStorage.getItem("law"); } catch { /* private window */ }
  $("law").hidden = seen;
  $("lawOk").onclick = () => { $("law").hidden = true; try { localStorage.setItem("law", "1"); } catch { /* ignore */ } };
  await refresh();
})();
