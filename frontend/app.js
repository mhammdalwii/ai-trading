"use strict";

const state = {
  symbols: [], selected: null, tf: "M15", summary: {}, analysis: null, ticks: {}, unavailable: new Set(),
  config: null, token: localStorage.getItem("dashboardToken") || "",
};
const $ = (id) => document.getElementById(id);
const DIGITS = { XAUUSD: 2, BTCUSD: 2, ETHUSD: 2, EURUSD: 5, GBPUSD: 5, USDJPY: 3, AUDUSD: 5 };
const fmt = (sym, v) => (v == null ? "-" : Number(v).toFixed(DIGITS[sym] ?? 5));
const SIGNAL_LABEL = { BUY: "BUY", SELL: "SELL", WAIT_AND_SEE: "WAIT & SEE", NO_TRADE: "NO TRADE", ERROR: "ERROR" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (state.token) headers["X-Dashboard-Token"] = state.token;
  const res = await fetch(path, { ...opts, headers });
  const body = await res.json().catch(() => ({}));
  if (res.status === 401 && body.login_required) {
    // Sesi habis / belum login: kembali ke halaman login lalu balik ke dashboard
    window.location.href = "/login?next=" + encodeURIComponent(location.pathname + location.search);
    throw new Error("Silakan login dulu");
  }
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
  return body;
}

// ---------------------------------------------------------------- chart
let chart, candleSeries, ema50Series, ema200Series, priceLines = [];
function initChart() {
  if (!window.LightweightCharts) { $("chartFallback").classList.remove("hidden"); return; }
  const el = $("chart");
  chart = LightweightCharts.createChart(el, {
    layout: { background: { color: "#171b23" }, textColor: "#8b93a3" },
    grid: { vertLines: { color: "#20252f" }, horzLines: { color: "#20252f" } },
    timeScale: { timeVisible: true, borderColor: "#2a303c" },
    rightPriceScale: { borderColor: "#2a303c" },
    crosshair: { mode: 0 },
    autoSize: true,
  });
  candleSeries = chart.addCandlestickSeries({ upColor: "#26a69a", downColor: "#ef5350", borderVisible: false, wickUpColor: "#26a69a", wickDownColor: "#ef5350" });
  ema50Series = chart.addLineSeries({ color: "#4c8dff", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: "EMA50" });
  ema200Series = chart.addLineSeries({ color: "#f5a623", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: "EMA200" });
}

function ema(values, period) {
  const k = 2 / (period + 1); const out = []; let prev = null;
  values.forEach((v, i) => {
    prev = prev == null ? v : v * k + prev * (1 - k);
    out.push(i >= period - 1 ? prev : null);
  });
  return out;
}

// Pair yang tidak ada di broker (mis. ETHUSD/BTCUSD di akun demo MetaQuotes): jangan diminta ke server
const isUnavailable = (sym) => state.unavailable.has(sym);

async function loadChart() {
  if (!chart || !state.selected || isUnavailable(state.selected)) return;
  const sym = state.selected;
  const data = await api(`/api/candles/${sym}?timeframe=${state.tf}&count=500`);
  const c = data.candles.map((x) => ({ time: Math.floor(new Date(x.time).getTime() / 1000), open: x.open, high: x.high, low: x.low, close: x.close }));
  const precision = DIGITS[sym] ?? 5;
  candleSeries.applyOptions({ priceFormat: { type: "price", precision, minMove: 1 / 10 ** precision } });
  candleSeries.setData(c);
  const closes = c.map((x) => x.close);
  const line = (arr) => arr.map((v, i) => (v == null ? null : { time: c[i].time, value: v })).filter(Boolean);
  ema50Series.setData(line(ema(closes, 50)));
  ema200Series.setData(line(ema(closes, 200)));
  drawLevels();
}

function drawLevels() {
  if (!candleSeries) return;
  priceLines.forEach((l) => candleSeries.removePriceLine(l)); priceLines = [];
  const a = state.analysis;
  if (!a || a.entry == null || a.symbol !== state.selected) return;
  const add = (price, color, title) => priceLines.push(candleSeries.createPriceLine({ price, color, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title }));
  add(a.entry, "#4c8dff", "Entry"); add(a.stop_loss, "#ef5350", "SL");
  add(a.take_profit_1, "#26a69a", "TP1"); add(a.take_profit_2, "#26a69a", "TP2");
}

// ---------------------------------------------------------------- pairs list
function renderPairs() {
  $("pairs").innerHTML = state.symbols.map((sym) => {
    const s = state.summary[sym] || {}; const t = state.ticks[sym];
    const conf = s.confidence ?? 0;
    if (isUnavailable(sym)) {
      return `<button class="pair na ${sym === state.selected ? "active" : ""}" data-sym="${sym}" title="Simbol ini tidak tersedia di akun broker Anda">
      <div class="top"><span class="sym">${sym}</span><span class="badge">N/A</span></div>
      <div class="top"><span class="muted small">Tidak tersedia di broker</span></div>
    </button>`;
    }
    return `<button class="pair ${sym === state.selected ? "active" : ""}" data-sym="${sym}">
      <div class="top"><span class="sym">${sym}</span><span class="badge ${esc(s.signal)}">${SIGNAL_LABEL[s.signal] || "…"}</span></div>
      <div class="top"><span class="px mono">${t ? fmt(sym, t.bid) : "-"}</span><span class="muted small">${s.confidence != null ? conf.toFixed(0) + "%" : ""}</span></div>
      <div class="mini"><div style="width:${conf}%"></div></div>
    </button>`;
  }).join("");
}
$("pairs").addEventListener("click", (e) => {
  const btn = e.target.closest(".pair"); if (!btn) return;
  selectSymbol(btn.dataset.sym);
});

async function selectSymbol(sym) {
  state.selected = sym; state.analysis = null; resetAI();
  localStorage.setItem("selectedSymbol", sym);
  renderPairs(); renderAnalysis();
  $("symTitle").textContent = sym;
  if (isUnavailable(sym)) { showUnavailable(sym); return; }
  await Promise.all([loadAnalysis(), loadChart().catch(showError)]);
}

// ---------------------------------------------------------------- analysis panel
function showUnavailable(sym) {
  if (candleSeries) { candleSeries.setData([]); ema50Series.setData([]); ema200Series.setData([]); }
  $("symPrice").textContent = "";
  $("sigBadge").className = "badge"; $("sigBadge").textContent = "Tidak tersedia";
  $("warnings").innerHTML = `<li>${esc(sym)} tidak tersedia di akun broker Anda, jadi tidak ada harga, chart, maupun sinyal. Pilih pair lain.</li>`;
}

async function loadAnalysis() {
  const sym = state.selected;
  if (!sym || isUnavailable(sym)) return;
  try {
    const a = await api(`/api/analysis/${sym}`);
    if (sym !== state.selected) return;
    state.analysis = a;
    state.summary[sym] = { ...state.summary[sym], signal: a.signal, confidence: a.confidence };
    renderAnalysis(); renderPairs(); drawLevels();
  } catch (e) { showError(e); }
}

function renderAnalysis() {
  const a = state.analysis; const sym = state.selected;
  const badge = $("sigBadge");
  badge.className = "badge " + (a ? a.signal : "");
  badge.textContent = a ? SIGNAL_LABEL[a.signal] : "Memuat…";
  $("sigTime").textContent = a ? new Date(a.time).toLocaleTimeString("id-ID") : "";
  $("confVal").textContent = a ? `${a.confidence.toFixed(1)}%` : "-";
  $("confBar").style.width = a ? `${a.confidence}%` : "0";
  $("confBar").style.background = !a ? "" : a.confidence > 80 ? "var(--pos)" : a.confidence >= 60 ? "var(--accent)" : "var(--muted)";
  $("lvEntry").textContent = fmt(sym, a?.entry); $("lvSL").textContent = fmt(sym, a?.stop_loss);
  $("lvTP1").textContent = fmt(sym, a?.take_profit_1); $("lvTP2").textContent = fmt(sym, a?.take_profit_2);
  $("warnings").innerHTML = (a?.warnings || []).map((w) => `<li>${esc(w)}</li>`).join("");
  $("factors").innerHTML = (a?.factors || []).map((f) => `<tr>
      <td>${esc(f.name)}<div class="note">${esc(f.note)}</div></td>
      <td class="pts ${f.points > 0 ? "pos" : "muted"}">${f.points} / ${f.max_points}</td></tr>`).join("");
  const tradable = a && (a.signal === "BUY" || a.signal === "SELL");
  const btn = $("execBtn");
  btn.disabled = !tradable;
  btn.textContent = tradable ? `Execute ${a.signal} to MT5` : "Execute to MT5";
}

// ---------------------------------------------------------------- execute
$("execBtn").addEventListener("click", () => {
  const a = state.analysis; if (!a) return;
  const lot = parseFloat($("lot").value);
  const tpKey = $("tpChoice").value;
  const tp = tpKey === "tp1" ? a.take_profit_1 : a.take_profit_2;
  $("confirmText").innerHTML = `<strong>${a.signal} ${esc(a.symbol)}</strong> ${lot} lot<br>
    Entry ±${fmt(a.symbol, a.entry)} · SL ${fmt(a.symbol, a.stop_loss)} · TP ${fmt(a.symbol, tp)}<br>
    Confidence ${a.confidence.toFixed(1)}%${state.config?.data_source === "mock" ? "<br><em>Mode simulasi: order tidak dikirim ke broker.</em>" : ""}`;
  $("confirm").returnValue = "";
  $("confirm").showModal();
});
$("confirm").addEventListener("close", async () => {
  if ($("confirm").returnValue !== "ok") return;
  const a = state.analysis; const msg = $("execMsg");
  msg.className = "exec-msg muted"; msg.textContent = "Mengirim order…";
  $("execBtn").disabled = true;
  try {
    if (state.config?.token_required && !state.token) {
      state.token = prompt("Masukkan token dashboard") || "";
      localStorage.setItem("dashboardToken", state.token);
    }
    const res = await api(`/api/execute/${a.symbol}`, {
      method: "POST",
      body: JSON.stringify({ volume: parseFloat($("lot").value), take_profit: $("tpChoice").value, expected_signal: a.signal }),
    });
    msg.className = "exec-msg pos";
    msg.textContent = `Order terisi: ${res.side} ${res.volume} lot @ ${fmt(a.symbol, res.result.price)} (tiket ${res.result.order})`;
    loadPositions(); loadOrderLog();
  } catch (e) {
    msg.className = "exec-msg neg"; msg.textContent = `Gagal: ${e.message}`;
    if (/token/i.test(e.message)) { state.token = ""; localStorage.removeItem("dashboardToken"); }
    loadOrderLog(); loadAnalysis();
  } finally { renderAnalysis(); }
});

// ---------------------------------------------------------------- penjelasan AI (Claude)
function resetAI() {
  $("aiOut").className = "ai-out muted";
  $("aiOut").textContent = 'Klik "Jelaskan" untuk penjelasan sinyal pair ini. AI hanya menjelaskan, tidak mengirim order.';
  $("aiProvider").textContent = "";
}
$("aiBtn").addEventListener("click", async () => {
  const sym = state.selected; if (!sym) return;
  const out = $("aiOut");
  out.className = "ai-out muted"; out.textContent = "Meminta penjelasan…";
  $("aiBtn").disabled = true;
  try {
    if (state.config?.token_required && !state.token) {
      state.token = prompt("Masukkan token dashboard") || "";
      localStorage.setItem("dashboardToken", state.token);
    }
    const r = await api(`/api/ai/${sym}`, { method: "POST", body: JSON.stringify({ question: $("aiQuestion").value || null }) });
    if (sym !== state.selected) return;
    out.className = "ai-out";
    out.innerHTML = `<strong>${esc(r.headline)}</strong><p>${esc(r.executive_summary)}</p>
      <p class="warn-text">${esc(r.news_and_risk_note)}</p>
      <ol>${(r.action_plan || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ol>`;
    $("aiProvider").textContent = r.provider === "claude" ? `Claude (${r.model})${r.cached ? ", cache" : ""}` : `Otomatis: ${r.model}`;
  } catch (e) {
    out.className = "ai-out neg"; out.textContent = `Gagal: ${e.message}`;
    if (/token/i.test(e.message)) { state.token = ""; localStorage.removeItem("dashboardToken"); }
  } finally { $("aiBtn").disabled = false; }
});

// ---------------------------------------------------------------- positions, news, log
async function loadPositions() {
  try {
    const rows = await api("/api/positions");
    $("positions").innerHTML = rows.length ? rows.map((p) => `<tr>
      <td>${esc(p.symbol)}</td><td class="${p.side === "BUY" ? "pos" : "neg"}">${p.side}</td><td>${p.volume}</td>
      <td class="mono">${fmt(p.symbol, p.price_open)}</td><td class="mono">${fmt(p.symbol, p.sl)}</td><td class="mono">${fmt(p.symbol, p.tp)}</td>
      <td class="mono ${p.profit >= 0 ? "pos" : "neg"}">${p.profit.toFixed(2)}</td>
      <td><button data-ticket="${p.ticket}">Tutup</button></td></tr>`).join("")
      : `<tr><td colspan="8" class="muted">Belum ada posisi</td></tr>`;
  } catch (e) { /* status koneksi sudah ditampilkan di header */ }
}
$("positions").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-ticket]"); if (!btn) return;
  if (!confirm(`Tutup posisi #${btn.dataset.ticket}?`)) return;
  btn.disabled = true;
  try { await api(`/api/positions/${btn.dataset.ticket}/close`, { method: "POST" }); }
  catch (err) { alert(`Gagal menutup posisi: ${err.message}`); }
  loadPositions(); loadOrderLog();
});

async function loadNews() {
  try {
    const n = await api("/api/news?hours=24");
    const pill = $("newsStatus");
    if (n.blocked_symbols.length) { pill.className = "pill warn"; pill.textContent = `WAIT & SEE: ${n.blocked_symbols.join(", ")}`; }
    else if (n.source === "disabled") { pill.className = "pill warn"; pill.textContent = "Filter berita nonaktif"; }
    else if (!n.source) { pill.className = "pill bad"; pill.textContent = "Kalender berita tidak tersedia"; }
    else if (n.stale) {
      const at = n.fetched_at ? new Date(n.fetched_at).toLocaleString("id-ID", { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "?";
      pill.className = "pill warn"; pill.textContent = `Berita: data cache ${at} (${n.source})`;
    }
    else { pill.className = "pill ok"; pill.textContent = `Berita: aman (${n.source})`; }
    pill.title = n.error || "";
    $("news").innerHTML = n.events.length ? n.events.map((e) => `<li><span class="mono">${new Date(e.time).toLocaleString("id-ID", { weekday: "short", hour: "2-digit", minute: "2-digit" })}</span>
      <strong>${esc(e.currency)}</strong> ${esc(e.title)}</li>`).join("")
      : `<li class="muted">${n.source ? "Tidak ada berita high impact" : esc(n.error || "Tidak ada data")}</li>`;
  } catch (e) { /* abaikan */ }
}

async function loadOrderLog() {
  try {
    const rows = await api("/api/orders/log?limit=30");
    $("orderLog").innerHTML = rows.length ? rows.map((r) => {
      const t = new Date(r.logged_at).toLocaleTimeString("id-ID");
      const what = r.action === "close" ? `Tutup #${r.ticket}` : r.status === "auto_disabled" ? "Auto-Trigger dimatikan"
        : `${r.trigger === "auto" ? "[AUTO] " : ""}${r.side || ""} ${r.symbol || ""} ${r.volume ?? ""}`;
      return `<li><span class="muted">${t}</span> ${esc(what)} <span class="${r.status === "rejected" ? "neg" : "pos"}">${esc(r.status)}</span>${r.reason ? `<div class="muted">${esc(r.reason)}</div>` : ""}</li>`;
    }).join("") : `<li class="muted">Belum ada order</li>`;
  } catch (e) { /* abaikan */ }
}

// ---------------------------------------------------------------- auto-trigger
let autoState = null;
function renderAuto(a) {
  autoState = a;
  $("autoToggle").checked = a.enabled;
  $("autoToggle").closest(".switch").classList.toggle("on", a.enabled);
  $("autoLabel").textContent = `Auto-Trigger ${a.enabled ? "ON" : "OFF"}`;
  const r = a.rules;
  $("autoStatus").innerHTML = `${a.enabled ? '<span class="pos">Aktif</span>' : '<span class="muted">Mati</span>'}
    · skor &gt; ${r.min_confidence}% · ${r.lot} lot · trade hari ini ${a.trades_today}
    ${a.disabled_reason ? `<div class="neg">Dimatikan otomatis: ${esc(a.disabled_reason)}</div>` : ""}
    ${a.last_run ? `<div class="muted">Cek terakhir ${new Date(a.last_run).toLocaleTimeString("id-ID")}</div>` : ""}`;
  $("autoDecisions").innerHTML = Object.entries(a.decisions || {}).map(([sym, d]) =>
    `<tr><td>${esc(sym)}</td><td class="muted">${esc(d)}</td></tr>`).join("");
  $("autoActivity").innerHTML = (a.activity || []).slice(0, 8).map((x) =>
    `<li><span class="muted">${new Date(x.time).toLocaleTimeString("id-ID")}</span> ${x.symbol ? esc(x.symbol) + " " : ""}<span class="${x.kind === "TRADE" ? "pos" : x.kind === "KILL" || x.kind === "ERROR" ? "neg" : ""}">${esc(x.message)}</span></li>`).join("");
}
async function loadAuto() { try { renderAuto(await api("/api/auto")); } catch (e) { /* abaikan */ } }

async function setAuto(on) {
  try {
    if (state.config?.token_required && !state.token) {
      state.token = prompt("Masukkan token dashboard") || "";
      localStorage.setItem("dashboardToken", state.token);
    }
    renderAuto(await api("/api/auto", { method: "POST", body: JSON.stringify({ enabled: on }) }));
  } catch (e) { alert(`Gagal mengubah Auto-Trigger: ${e.message}`); loadAuto(); }
}

$("autoToggle").addEventListener("change", (e) => {
  if (!e.target.checked) { setAuto(false); return; }
  e.target.checked = false; // tunggu konfirmasi
  const r = autoState?.rules || {};
  $("autoThreshold").textContent = r.min_confidence ?? 80;
  $("autoRules").innerHTML = [
    `Lot per order: ${r.lot}`,
    `Maksimal ${r.max_open_positions} posisi terbuka, 1 posisi per pair`,
    `Jeda ${r.cooldown_minutes} menit per pair setelah auto-trade`,
    "Jumlah auto-trade per hari tidak dibatasi",
    `Mati otomatis jika equity turun ${r.max_daily_loss_percent}% dalam sehari`,
    `Pair: ${(r.symbols || []).join(", ")}`,
  ].map((x) => `<li>${esc(x)}</li>`).join("");
  $("autoConfirm").returnValue = "";
  $("autoConfirm").showModal();
});
$("autoConfirm").addEventListener("close", () => { if ($("autoConfirm").returnValue === "ok") setAuto(true); });

// ---------------------------------------------------------------- status & loops
async function loadHealth() {
  const conn = $("conn");
  try {
    const h = await api("/api/health");
    conn.className = "pill " + (h.connected ? "ok" : "bad");
    conn.textContent = h.connected ? (h.data_source === "mock" ? "Mode simulasi" : "MT5 terhubung") : "MT5 terputus";
    $("account").textContent = h.account ? `${h.account.server} · Balance ${h.account.balance.toFixed(2)} ${h.account.currency} · Equity ${h.account.equity.toFixed(2)}` : "";
  } catch (e) { conn.className = "pill bad"; conn.textContent = "Backend tidak merespons"; }
}

async function loadTicks() {
  try {
    const rows = await api("/api/ticks");
    rows.forEach((t) => (state.ticks[t.symbol] = t));
    // /api/ticks hanya mengembalikan pair yang ada di broker; sisanya ditandai tidak tersedia
    const got = new Set(rows.map((t) => t.symbol));
    const wasNA = isUnavailable(state.selected);
    state.unavailable = new Set(rows.length ? state.symbols.filter((s) => !got.has(s)) : []);
    if (state.selected && wasNA && !isUnavailable(state.selected)) selectSymbol(state.selected);
    const t = state.ticks[state.selected];
    if (t) $("symPrice").textContent = `Bid ${fmt(t.symbol, t.bid)} · Ask ${fmt(t.symbol, t.ask)} · Spread ${t.spread_points}`;
    renderPairs();
  } catch (e) { /* abaikan */ }
}

async function loadSummary() {
  try {
    const rows = await api("/api/analysis");
    rows.forEach((r) => (state.summary[r.symbol] = r));
    renderPairs();
  } catch (e) { /* abaikan */ }
}

function showError(e) { const m = $("execMsg"); m.className = "exec-msg neg"; m.textContent = e.message; }

document.querySelectorAll(".tf").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tf").forEach((x) => x.classList.toggle("active", x === b));
  state.tf = b.dataset.tf; loadChart().catch(showError);
}));

setInterval(() => ($("clock").textContent = new Date().toLocaleTimeString("id-ID")), 1000);

async function boot() {
  initChart();
  state.config = await api("/api/config").catch(() => ({ symbols: Object.keys(DIGITS), default_lot: 0.01, max_lot: 1 }));
  state.symbols = state.config.symbols;
  api("/api/auth/me").then((me) => {
    if (!me.auth_enabled) return;
    $("userName").textContent = me.username || "";
    $("logoutForm").classList.remove("hidden");
  }).catch(() => {});
  $("lot").value = state.config.default_lot; $("lot").max = state.config.max_lot;
  const saved = localStorage.getItem("selectedSymbol");
  await Promise.all([loadHealth(), loadTicks()]);
  const available = state.symbols.filter((s) => !isUnavailable(s));
  await selectSymbol(available.includes(saved) ? saved : (available[0] || state.symbols[0]));
  loadSummary(); loadPositions(); loadNews(); loadOrderLog(); loadAuto();
  setInterval(() => { loadAuto(); loadOrderLog(); }, 10000);
  setInterval(loadTicks, 3000);
  setInterval(loadPositions, 5000);
  setInterval(loadHealth, 15000);
  setInterval(() => { loadAnalysis(); loadSummary(); }, 30000);
  setInterval(() => loadChart().catch(() => {}), 60000);
  setInterval(loadNews, 300000);
}
boot();
