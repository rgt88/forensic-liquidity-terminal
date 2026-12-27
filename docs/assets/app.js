(function () {
  "use strict";
  const { esc } = Charts, $ = (s, r = document) => r.querySelector(s), view = $("#view");
  const bundled = window.__BUNDLE__ || null; // only set in a single-file preview
  let U, primary, state = { ticket: 0, q: "", sector: "", flag: "", impact: "", rating: "", min: "0", sort: "traded", show: 40, anchor: "52-week low", days: 250, compare: null, last: null };
  const cache = {};

  // ---------- loading
  async function get(path, text) {
    if (bundled) { if (!(path in bundled)) throw new Error(path + " not found"); return bundled[path]; }
    const r = await fetch("./data/" + path, { cache: "no-cache" });
    if (!r.ok) throw new Error(`${path} returned ${r.status}`);
    return text ? r.text() : r.json();
  }
  const detail = async (t) => cache[t] || (cache[t] = await get(`tickers/${encodeURIComponent(t)}.json`));

  // ---------- formatting
  const SYM = { IDR: "Rp", USD: "$" };
  const sym = (c) => SYM[c] || c + " ";
  function money(x, ccy) {
    if (x == null) return "n/a";
    const a = Math.abs(x), s = x < 0 ? "-" : "";
    for (const [lim, suf] of [[1e12, "tn"], [1e9, "bn"], [1e6, "m"]]) if (a >= lim) return s + sym(ccy) + (a / lim).toLocaleString("en", { maximumSignificantDigits: 3 }) + suf;
    return s + sym(ccy) + a.toLocaleString("en", { maximumFractionDigits: a < 10 ? 2 : 0 });
  }
  const compact = (x) => x.toLocaleString("en", { notation: "compact", maximumSignificantDigits: 3 });
  const pct = (x, d = 0) => (x == null ? "n/a" : (x * 100).toFixed(d) + "%");
  const share = (x) => (x == null ? "n/a" : x > 9.995 ? Math.round(x) + "x" : x > 1.995 ? x.toFixed(1) + "x" : pct(x, x < 0.1 ? 1 : 0));
  const signed = (x) => (x == null ? "n/a" : (x > 0 ? "+" : "") + pct(x));
  const score = (x) => (x == null ? "n/a" : Math.round(x));
  const num = (x, d = 1) => (x == null ? "n/a" : x.toFixed(d));
  const day = (s, full) => new Date(s + "T00:00:00Z").toLocaleDateString("en-GB", { timeZone: "UTC", day: "numeric", month: "short", ...(full ? { year: "numeric" } : {}) });
  /** Which months the accounts cover, and whether that is current. */
  const asOf = (p) => (!p ? "No accounts" : p.label.replace("TTM ", "12 months to ") + (p.current ? "" : ", not current"));
  const NAMES = { KS_CASH_DIVERGENCE: "Cash divergence", KS_GOVERNANCE_OVERRIDE: "Governance", KS_LIQUIDITY_TRAP: "Liquidity trap" };
  const STATES = { tripped: "Tripped", clear: "Clear", not_assessed: "Not assessed" };
  const RATINGS = { OVERWEIGHT: ["Overweight", "M5 0L10 9H0Z"], NEUTRAL: ["Neutral", "M0 1H10V8H0Z"], UNDERWEIGHT: ["Underweight", "M5 9L0 0H10Z"], "NOT RATED": ["Not rated", "M0 4H10V5.5H0Z"] };
  const CHECKS = { pass: "Pass", warn: "Watch", fail: "Fail", missing: "No data", not_applicable: "Not used" };

  // ---------- ticket
  const fxOf = (m) => U.fx_price_per_usd[m];
  /** The control is in the first market's currency. Other markets get the same USD amount. */
  function ticketFor(r) {
    if (r.market === primary) return state.ticket;
    const a = fxOf(primary), b = fxOf(r.market);
    return a && b ? (state.ticket / a) * b : U.markets[r.market].default_ticket;
  }
  const ev = (r) => Model.evaluateTicket(r, ticketFor(r), U.config);

  function setupTicket() {
    const m = U.markets[primary], [lo, hi] = m.ticket_range, sl = $("#slider");
    const toPos = (v) => (Math.log(v / lo) / Math.log(hi / lo)) * 1000;
    const fromPos = (p) => { const v = lo * Math.pow(hi / lo, p / 1000), k = Math.pow(10, Math.floor(Math.log10(v)) - 1); return Math.round(v / k) * k; };
    $("#presets").innerHTML = m.standard_tickets.map((t) => `<button type="button" data-t="${t}">${money(t, m.currency)}</button>`).join("");
    const paint = () => {
      const fx = fxOf(primary);
      $("#ticket-out").innerHTML = money(state.ticket, m.currency) + (fx && fx !== 1 ? `<small>about ${money(state.ticket / fx, "USD")}</small>` : "");
      sl.setAttribute("aria-valuetext", money(state.ticket, m.currency));
      document.querySelectorAll("#presets button").forEach((b) => b.setAttribute("aria-pressed", +b.dataset.t === state.ticket));
    };
    const set = (v, move) => { state.ticket = v; if (move) sl.value = toPos(v); paint(); if (onTicket) onTicket(); };
    sl.oninput = () => set(fromPos(+sl.value), false);
    $("#presets").onclick = (e) => { const b = e.target.closest("button"); if (b) set(+b.dataset.t, true); };
    state.ticket = m.default_ticket; sl.value = toPos(state.ticket); paint();
    $("#ticket").hidden = false;
  }
  let onTicket = null, addCompany = null;

  // ---------- pieces
  function breaker(k, size = 26) {
    const h = size * 1.6, s = k.state;
    const lever = s === "clear" ? `<rect class="up" x="6" y="6" width="14" height="14" rx="2"/>` : s === "tripped" ? `<rect class="down" x="6" y="22" width="14" height="14" rx="2"/>` : `<rect class="unk" x="6.5" y="14.5" width="13" height="13" rx="2"/>`;
    const t = `${NAMES[k.id]}: ${STATES[s]}`;
    return `<svg class="breaker ${s}" width="${size}" height="${h}" viewBox="0 0 26 42" role="img" aria-label="${t}"><title>${t}</title><rect class="case" x="1" y="1" width="24" height="40" rx="4"/><rect class="slot" x="4" y="4" width="18" height="34" rx="2"/>${lever}</svg>`;
  }
  const rating = (e) => { const [n, d] = RATINGS[e.rating]; return `<span class="rating"><svg width="10" height="9" aria-hidden="true"><path d="${d}" fill="currentColor"/></svg>${n}</span>`; };
  function meter(e) {
    const c = U.config.market, full = c.participation_kill * 1.6, p = e.participation, w = p == null ? 100 : Math.min(100, (p / full) * 100);
    const cls = p == null || p > c.participation_kill ? "over" : p > c.participation_warn ? "warn" : "";
    const word = p == null ? "No trading" : p > c.participation_kill ? "above limit" : p > c.participation_warn ? "slippage" : "";
    return `<div class="meter"><div class="bar"><i class="${cls}" style="width:${w}%"></i><b style="left:${(c.participation_warn / full) * 100}%"></b><b style="left:${(c.participation_kill / full) * 100}%"></b></div>${share(p)} <small>${word}</small></div>`;
  }
  const options = (list, cur) => list.map(([v, t]) => `<option value="${esc(v)}"${String(v) === String(cur) ? " selected" : ""}>${esc(t)}</option>`).join("");
  // A native select with 900 companies is unusable on a phone, so this is a text box with suggestions.
  const picker = (route, label, hint) => `<label class="sub">${label}<br><input type="search" list="all" data-pick="${route}" placeholder="${hint}" autocomplete="off" autocapitalize="characters" enterkeyhint="go"></label>`;
  function find(text) {
    const q = text.trim().toUpperCase(); if (!q) return null;
    return U.rows.find((r) => r.ticker === q.split(/[\s,]/)[0]) || U.rows.find((r) => r.name.toUpperCase().includes(q)) || null;
  }
  const table = (head, rows, cls = "") => `<div class="scroll"><table class="${cls}"><thead><tr>${head.map(([t, n]) => `<th scope="col"${n ? ' class="num"' : ""}>${t}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
  const list = (a) => `<ul class="plain">${a.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;

  // ---------- screener
  const SORTS = {
    traded: ["Most traded", (a, b) => (b.r.market_data.metrics.adtv_20d || 0) - (a.r.market_data.metrics.adtv_20d || 0)],
    tripped: ["Most switches tripped", (a, b) => b.e.tripped - a.e.tripped || (a.r.forensic.score ?? 101) - (b.r.forensic.score ?? 101)],
    composite: ["Best composite score", (a, b) => (b.e.composite ?? -1) - (a.e.composite ?? -1)],
    forensic: ["Weakest accounting", (a, b) => (a.r.forensic.score ?? 101) - (b.r.forensic.score ?? 101)],
    impact: ["Hardest to exit", (a, b) => (b.e.participation ?? 1e9) - (a.e.participation ?? 1e9)],
    upside: ["Largest base-case upside", (a, b) => (b.r.valuation.scenarios?.base.upside ?? -9) - (a.r.valuation.scenarios?.base.upside ?? -9)],
    ticker: ["Ticker", (a, b) => a.r.ticker.localeCompare(b.r.ticker)],
  };
  function screener() {
    const sectors = [...new Set(U.rows.map((r) => r.sector))].sort();
    view.innerHTML = `<h1 hidden>Screener</h1><p class="lede" id="lede" aria-live="polite"></p>
      <div class="filters">
        <label>Search<input type="search" data-k="q" placeholder="Ticker or name" value="${esc(state.q)}"></label>
        <label>Sector<select data-k="sector">${options([["", "All sectors"], ...sectors.map((s) => [s, s])], state.sector)}</select></label>
        <label>Red flags<select data-k="flag">${options([["", "Any state"], ["1", "At least one tripped"], ["2", "Overweight blocked (2 or more)"], ["KS_CASH_DIVERGENCE", "Cash divergence tripped"], ["KS_GOVERNANCE_OVERRIDE", "Governance tripped"], ["KS_LIQUIDITY_TRAP", "Liquidity trap tripped"], ["none", "None tripped"], ["listed", "On the concentration list"], ["old", "Accounts not current"]], state.flag)}</select></label>
        <label>Ticket against ADTV<select data-k="impact">${options([["", "Any size"], ["ok", "Up to 10%"], ["warn", "10% to 25%"], ["over", "Above 25%"]], state.impact)}</select></label>
        <label>Rating<select data-k="rating">${options([["", "Any rating"], ...Object.entries(RATINGS).map(([k, v]) => [k, v[0]])], state.rating)}</select></label>
        <label>Forensic score<select data-k="min">${options([["0", "Any score"], ["40", "40 or more"], ["60", "60 or more"], ["80", "80 or more"]], state.min)}</select></label>
        <label>Sort by<select data-k="sort">${options(Object.entries(SORTS).map(([k, v]) => [k, v[0]]), state.sort)}</select></label>
      </div><p class="sub" id="count" style="margin-bottom:8px"></p><div class="sheet" id="rows"></div><div id="more"></div>
      <p class="sub" style="margin-top:12px">Switch order: cash divergence, governance, liquidity trap. Lever up is clear, red lever down is tripped, dashed is not assessed.${bundled ? "" : ' <a href="data/universe.csv" download>Download CSV</a>'}</p>`;
    const draw = () => {
      const all = U.rows.map((r) => ({ r, e: ev(r) })), c = U.config.market;
      const priced = all.filter((x) => x.r.market_data.ok).length, clear = all.filter((x) => x.e.liquidity.state === "clear").length;
      $("#lede").textContent = `You can sell ${money(state.ticket, U.markets[primary].currency)} without tripping the liquidity switch in ${clear} of ${priced} companies.`;
      const rows = all.filter(({ r, e }) => {
        const p = e.participation;
        return (!state.q || (r.ticker + " " + r.name).toLowerCase().includes(state.q.toLowerCase())) && (!state.sector || r.sector === state.sector)
          && (!state.flag || (state.flag === "listed" ? r.listed : state.flag === "old" ? !r.period || !r.period.current : state.flag === "none" ? e.tripped === 0 : /^\d$/.test(state.flag) ? e.tripped >= +state.flag : e.switches.some((k) => k.id === state.flag && k.state === "tripped")))
          && (!state.impact || (state.impact === "ok" ? p != null && p <= c.participation_warn : state.impact === "warn" ? p > c.participation_warn && p <= c.participation_kill : p == null || p > c.participation_kill))
          && (!state.rating || e.rating === state.rating)
          && (+state.min === 0 || (r.forensic.score ?? -1) >= +state.min);
      }).sort(SORTS[state.sort][1]);
      const c0 = U.coverage;
      $("#count").textContent = `${rows.length} of ${all.length} companies.` + (c0.with_statements < c0.companies ? ` Yahoo has accounts for ${c0.with_statements} of them.` : "");
      const rest = rows.length - state.show;
      $("#more").innerHTML = rest > 0 ? `<button class="btn" type="button" data-more style="margin-top:12px">Show ${Math.min(40, rest)} more</button>` : "";
      $("#rows").innerHTML = rows.length ? `<table class="radar"><thead><tr><th scope="col"><button data-s="ticker">Company</button></th><th scope="col">Rating</th><th scope="col"><button data-s="tripped">Kill-switches</button></th><th scope="col" class="num"><button data-s="forensic">Forensic</button></th><th scope="col" class="num">Execution</th><th scope="col"><button data-s="impact">Ticket / ADTV</button></th><th scope="col" class="num">Days to exit</th><th scope="col" class="num"><button data-s="upside">Base case</button></th><th scope="col" class="num opt">Data found</th></tr></thead><tbody>` + rows.slice(0, state.show).map(({ r, e }) => {
        const up = r.valuation.scenarios ? r.valuation.scenarios.base.upside : null;
        const why = e.rating === "NOT RATED" ? (r.period && !r.period.current ? "Accounts too old" : "Needs more data") : e.capped ? "Capped by switches" : e.overweight_blocked ? "Overweight blocked" : "";
        return `<tr class="${e.overweight_blocked ? "hot" : ""}"><td class="who"><a href="#/sheet/${encodeURIComponent(r.ticker)}">${esc(r.ticker)}</a><small>${esc(r.name)}${r.stale ? `. Last trade ${day(r.market_data.metrics.last_date, true)}` : ""}</small></td>
          <td class="rate">${rating(e)}<span class="tag">${why}</span><span class="tag">${asOf(r.period)}</span></td><td class="trio-cell"><div class="trio">${e.switches.map((k) => breaker(k)).join("")}</div></td>
          <td class="num m" data-l="Forensic">${score(r.forensic.score)}</td><td class="num m" data-l="Execution">${score(e.market_score)}</td><td class="imp">${meter(e)}</td>
          <td class="num opt2 m" data-l="Days to exit">${num(e.days)}</td><td class="num m" data-l="Base case"><span class="${up > 0 ? "up" : up < 0 ? "dn" : ""}">${signed(up)}</span></td><td class="num opt">${pct(r.forensic.completeness)}</td></tr>`;
      }).join("") + "</tbody></table>" : `<p class="empty">No company matches these filters. Set one of them back to "Any".</p>`;
    };
    view.oninput = view.onchange = (e) => { const k = e.target.dataset.k; if (k && state[k] !== e.target.value) { state[k] = e.target.value; state.show = 40; draw(); } };
    view.onclick = (e) => { if (e.target.closest("[data-more]")) { state.show += 40; draw(); return; } const b = e.target.closest("[data-s]"); if (b) { state.sort = b.dataset.s; $("[data-k=sort]").value = state.sort; draw(); } };
    onTicket = draw; draw();
  }

  // ---------- tear sheet
  async function sheet(t) {
    const r = await detail(t), md = r.market_data, m = md.metrics, v = r.valuation, L = r.lineage, ccy = r.currency, S = r.forensic.series, sc = r.statement_currency;
    const cols = (rows) => table([["Item"], ...S.map((s) => [esc(s.period), 1])], rows);
    const line = (name, f) => `<tr><th scope="row">${name}</th>${S.map((s) => `<td class="num">${f(s)}</td>`).join("")}</tr>`;
    view.innerHTML = `<div class="bar-row">${picker("sheet", "Open another company", "Ticker or name")}<div class="actions"><a class="btn" href="#/memo/${encodeURIComponent(t)}">Open IC memo</a></div></div>
      <div class="head"><div><h1>${esc(r.ticker)}</h1><p>${esc(r.name)}. ${esc(r.sector)}.</p><p class="sub">Accounts: ${asOf(r.period)}${r.period && r.model === "corporate" && !r.period.cash_current ? `. Cash flow: ${r.period.cash_label ? `${esc(r.period.cash_label)}, the newest Yahoo has` : "none on Yahoo"}` : ""}.</p></div>
        <div class="price">${m.last_price ? `<b>${money(m.last_price, ccy)}</b><br><span class="sub">Close on ${day(m.last_date, true)}</span>` : ""}</div></div>
      <div id="live"></div>
      <section><h2>Price, trend and where volume traded</h2><div class="sheet body">${md.ok ? `
        <div class="bar-row"><label class="sub">Period<br><select id="days">${options([[63, "3 months"], [125, "6 months"], [250, "1 year"]], state.days)}</select></label>
        <label class="sub">Anchor VWAP at<br><select id="anchor">${options(Object.entries(r.chart.avwap).map(([k, a]) => [k, `${k} (${day(a.date, true)})`]), state.anchor)}</select></label></div>
        <div class="legend">${Charts.LINES.map(([, n, c]) => `<span><i style="background:var(${c})"></i>${n}</span>`).join("")}<span><i class="box vol"></i>Volume, by day below and by price at right</span></div><div class="plot" id="price"></div>
        ${table([["Trend"], ["ATR extension", 1], ["RVOL", 1], ["ADTV_20D", 1], ["Earlier median day", 1], ["60-day return", 1]], [`<tr><td>${m.regime || "History too short"}<br><small>Daily: ${m.regime_daily || "n/a"}. Weekly: ${m.regime_weekly || "n/a"}.</small></td><td class="num">${num(m.extension_atr)}</td><td class="num">${num(m.rvol)}x</td><td class="num">${money(m.adtv_20d, ccy)}</td><td class="num">${money(m.adtv_baseline, ccy)}</td><td class="num">${signed(m.return_60d)}</td></tr>`])}
        ${md.pump_signals.length ? `<h3 style="margin:16px 0 6px">${md.is_pump ? "Spike pattern: price and volume jumped together" : "Spike signals, below the alarm level"}</h3>${list(md.pump_signals)}` : ""}` : `<p>${esc(md.reason)}</p>`}</div></section>
      <section><h2>What it takes to sell</h2><div class="sheet" id="sim"></div></section>
      <section><h2>Accounting tests</h2><div class="sheet">${table([["Test"], ["Result"], ["Finding"]], r.forensic.checks.map((c) => `<tr><td>${esc(c.label)}</td><td><span class="st ${c.status}">${CHECKS[c.status]}</span></td><td>${esc(c.detail)}</td></tr>`), "stack")}</div></section>
      ${S.length ? `<section class="two"><div><h2>Profit against cash</h2><div class="sheet body"><div class="legend"><span><i class="box" style="background:var(--s1)"></i>Net income</span><span><i class="box" style="background:var(--s2)"></i>Operating cash flow</span></div><div class="plot" id="cash"></div><p class="sub">In ${esc(sc)}. Net income is before minorities, to match consolidated cash flow.</p></div></div>
        <div><h2>Accrual ratio</h2><div class="sheet body">${r.model === "bank" ? `<p>Not used for banks. Loans and deposits run through operating cash flow, so the ratio says nothing about earnings quality.</p>` : `<div class="plot" id="accr"></div><p class="sub">(Net income - CFO - core investing cash flow) / average assets.</p>`}</div></div></section>
      <section><h2>Financial record</h2><div class="sheet">${cols([
        line("Revenue", (s) => money(s.revenue, sc)), line("Net income", (s) => money(s.net_income, sc)), line("Operating cash flow", (s) => money(s.cfo, sc)), line("Free cash flow", (s) => money(s.fcf, sc)),
        ...(r.model === "bank" ? [] : [line("CFO / net income", (s) => (s.cash_conversion == null ? "n/a" : num(s.cash_conversion, 2) + "x")), line("Days sales outstanding", (s) => num(s.dso, 0)), line("Days inventory", (s) => num(s.dio, 0)), line("Days payables", (s) => num(s.dpo, 0)),
          line("Debt due within a year", (s) => money(s.short_term_debt, sc)), line("Current lease", (s) => money(s.current_lease, sc)), line("Long-term debt", (s) => money(s.long_term_debt, sc)), line("Long-term lease", (s) => money(s.long_term_lease, sc)), line("Cash", (s) => money(s.cash, sc))]),
        line("Audited", (s) => (s.audited ? "Yes" : "Not confirmed"))])}</div></section>` : ""}
      <section><h2>Data trail</h2><div class="sheet body"><p>Source: ${esc(L.source)}${L.fetched_at ? `, fetched ${esc(L.fetched_at.slice(0, 10))}` : ""}. Latest period: ${esc(L.latest_period || "none")}. ${pct(r.forensic.completeness)} of the scored inputs were found.</p>
        ${L.gaps.length ? `<p style="margin-top:8px">Missing: ${esc(L.gaps.join(", "))}. Add them in <code>data/overrides/${esc(t)}.json</code>.</p>` : ""}
        ${L.notes.length ? `<div style="margin-top:8px">${list(L.notes)}</div>` : ""}
        ${L.overrides.length ? `<h3 style="margin:14px 0 4px">Analyst overrides</h3>${table([["Field"], ["From", 1], ["To", 1], ["Source"]], L.overrides.map((o) => `<tr><td>${esc(o.period)} ${esc(o.field)}</td><td class="num">${o.old == null ? "none" : compact(o.old)}</td><td class="num">${Math.abs(o.new) < 1 ? pct(o.new, 1) : compact(o.new)}</td><td>${esc(o.source)}<br><small>${esc(o.reviewed_by)}, ${esc(o.reviewed_on)}</small></td></tr>`))}` : ""}
        <details><summary>Where each number in ${esc(L.latest_period || "the latest period")} came from</summary>${table([["Field"], ["Origin"]], Object.entries(L.fields).map(([k, x]) => `<tr><td>${esc(k)}</td><td>${esc(x)}</td></tr>`))}</details></div></section>`;

    const live = () => {
      const e = ev(r), now = ticketFor(r);
      const reasons = (k) => (k.reasons.length ? k.reasons.join(" ") : "No trigger met.") + (k.id === "KS_GOVERNANCE_OVERRIDE" && r.governance_warnings.length ? " Watch: " + r.governance_warnings.join(" ") : "") + (k.id === "KS_LIQUIDITY_TRAP" && k.state === "clear" && e.slippage_warning ? ` Slippage warning: ticket is ${pct(e.participation)} of ADTV_20D.` : "");
      const bar = (n, x) => `<span>${n}</span><span class="track"><i style="width:${x || 0}%"></i></span><b>${score(x)}</b>`;
      $("#live").innerHTML = `<div class="board ${e.tripped ? "live" : ""}">${e.switches.map((k) => `<div class="${k.state === "tripped" ? "on" : ""}">${breaker(k, 44)}<div><h3>${NAMES[k.id]}</h3><strong>${STATES[k.state]}</strong><p>${esc(reasons(k))}</p></div></div>`).join("")}</div>
        <div class="verdict"><div>${rating(e)}<p class="sub">${e.rating === "NOT RATED" ? r.period && !r.period.current ? "The newest accounts on Yahoo are too old to rate today's condition." : `Under half of the scored inputs were found, or trading data is missing. See the data trail.` : e.capped ? "Scores allow overweight. Two or more tripped switches block it." : e.overweight_blocked ? "Overweight is blocked: two or more switches tripped." : `At a ticket of ${money(now, ccy)}.`}</p>
          <div class="scores">${bar("Forensic", r.forensic.score)}${bar("Execution", e.market_score)}${bar("Composite", e.composite)}</div></div>
          <div><h3>Valuation range per share</h3>${v.scenarios ? `<div class="plot" id="range"></div><p class="sub">${esc(v.method)}. Base case ${signed(v.scenarios.base.upside)} against price. Uses house assumptions: ${esc(Object.entries(v.assumptions).map(([k, x]) => `${k} ${typeof x === "number" ? (x < 1 ? pct(x, 1) : x + "x") : x}`).join(", "))}.</p>${v.notes.length ? list(v.notes) : ""}` : `<p style="margin-top:8px">No range. ${esc(v.reason)}</p>`}
          ${Object.keys(v.implied).length ? `<p class="sub" style="margin-top:8px">Priced today at ${[["pe", "P/E"], ["pb", "P/B"], ["ev_ebitda", "EV/EBITDA"], ["ev_revenue", "EV/sales"]].filter(([k]) => v.implied[k] != null).map(([k, n]) => `${num(v.implied[k])}x ${n}`).join(", ")}${v.implied.roe_priced_in != null ? `. The price assumes a ${pct(v.implied.roe_priced_in, 1)} ROE; it earns ${pct(v.implied.roe, 1)}` : ""}.</p>` : ""}</div></div>`;
      if (v.scenarios) Charts.range($("#range"), v.scenarios, m.last_price, (x) => money(x, ccy));
      const std = U.markets[r.market].standard_tickets, set = [...new Set([...std, now])].sort((a, b) => a - b);
      if (!md.ok) { $("#sim").innerHTML = `<p class="body">${esc(md.reason)}</p>`; return; }
      $("#sim").innerHTML = table([["Ticket"], ["Share of ADTV_20D"], ["Against earlier trading", 1], ["Days to exit", 1], ["Estimated cost", 1], ["Liquidity switch"]], set.map((x) => {
        const k = Model.evaluateTicket(r, x, U.config), cur = x === now;
        return `<tr class="${cur ? "now-row" : ""}"><td><b>${money(x, ccy)}</b>${cur ? "<br><small>Your ticket</small>" : ""}</td><td>${meter(k)}</td><td class="num">${share(k.participation_stressed)}</td><td class="num">${num(k.days)}</td><td class="num">${pct(k.cost, 2)}${k.cost == null ? "" : `<br><small>${money(k.cost * x, ccy)}</small>`}</td><td>${STATES[k.liquidity.state]}</td></tr>`;
      })) + `<p class="sub" style="padding:10px 14px">Marks at 10% and 25%. Exit assumes you take ${pct(U.config.market.max_daily_participation)} of daily trading. "Earlier trading" is the median day before the latest 20. Cost is half a tick plus a square-root impact estimate, not a quote.</p>`;
    };
    onTicket = live; live();
    if (md.ok) {
      if (!r.chart.avwap[state.anchor]) state.anchor = Object.keys(r.chart.avwap)[0];
      const draw = () => { const old = $("#price"), el = old.cloneNode(false); old.replaceWith(el); Charts.price(el, r.chart, { days: +state.days, anchor: state.anchor, fmt: (x) => x.toLocaleString("en", { maximumFractionDigits: x < 10 ? 2 : 0 }), compact, day, label: `${t} price with moving averages, anchored VWAP and volume profile. Use arrow keys to read values.` }); };
      $("#days").onchange = (e) => { state.days = e.target.value; draw(); };
      $("#anchor").onchange = (e) => { state.anchor = e.target.value; draw(); };
      draw();
    }
    if (S.length) {
      Charts.columns($("#cash"), S.map((s) => s.period), [{ name: "Net income", color: "--s1", values: S.map((s) => s.net_income) }, { name: "Operating cash flow", color: "--s2", values: S.map((s) => s.cfo) }], { fmt: (x) => (x === 0 ? "0" : money(x, sc)), label: "Net income and operating cash flow by period. Values are in the financial record table." });
      if ($("#accr")) Charts.columns($("#accr"), S.map((s) => s.period), [{ name: "Accrual ratio", color: "--s1", values: S.map((s) => s.accrual_ratio) }], { fmt: (x) => pct(x, Math.abs(x) < 0.1 && x !== 0 ? 1 : 0), refs: [[U.config.forensic.accrual_warn, "Watch above " + pct(U.config.forensic.accrual_warn)], [U.config.forensic.accrual_fail, "Fail above " + pct(U.config.forensic.accrual_fail)]], label: "Accrual ratio by period" });
    }
  }

  // ---------- compare
  async function compare(arg) {
    const known = (arg || "").split(",").map(decodeURIComponent).filter((t) => U.rows.some((r) => r.ticker === t));
    if (known.length) state.compare = known.slice(0, 4);
    if (!state.compare) state.compare = ["BBRI", "BRIS", "BMRI"].filter((t) => U.rows.some((r) => r.ticker === t));
    if (!state.compare.length) state.compare = U.rows.slice(0, 3).map((r) => r.ticker);
    view.innerHTML = `<h1 style="margin-bottom:14px">Compare companies</h1><div class="bar-row">${picker("add", "Add a company", "Ticker or name")}<div class="actions" id="chips"></div></div><div class="sheet" id="cmp"></div><p class="sub" style="margin-top:10px">Up to four at a time. Tap a ticker above to remove it.</p>`;
    const draw = async () => {
      const recs = await Promise.all(state.compare.map(detail));
      if (!$("#cmp")) return;
      $("#chips").innerHTML = state.compare.map((t) => `<button class="btn" type="button" data-drop="${esc(t)}" aria-label="Remove ${esc(t)}">${esc(t)} \u00d7</button>`).join("");
      $("[data-pick=add]").disabled = state.compare.length >= 4;
      if (!recs.length) { $("#cmp").innerHTML = `<p class="empty">Add a company above.</p>`; return; }
      const E = recs.map(ev), chk = (id) => (r) => { const c = r.forensic.checks.find((x) => x.id === id); return c ? `<span class="st ${c.status}">${CHECKS[c.status]}</span>` : "n/a"; };
      const cond = (label, f) => `<tr><th scope="row">${label}</th>${recs.map((r, i) => `<td>${f(r, E[i])}</td>`).join("")}</tr>`;
      const met = (k, f) => (r) => (r.market_data.ok ? f(r.market_data.metrics[k], r) : "n/a");
      $("#cmp").innerHTML = table([["Measure"], ...recs.map((r) => [`<a href="#/sheet/${encodeURIComponent(r.ticker)}">${esc(r.ticker)}</a><br>${esc(r.name)}`])], [
        cond("Rating", (r, e) => rating(e)), cond("Kill-switches", (r, e) => `<div class="trio">${e.switches.map((k) => breaker(k)).join("")}</div>`),
        cond("Forensic score", (r) => score(r.forensic.score)), cond("Execution score", (r, e) => score(e.market_score)), cond("Composite", (r, e) => score(e.composite)),
        cond("Ticket / ADTV", (r, e) => meter(e)), cond("Days to exit", (r, e) => num(e.days)), cond("Estimated cost", (r, e) => pct(e.cost, 2)),
        cond("Cash conversion", chk("cash_conversion")), cond("Accruals", chk("accruals")), cond("Working capital", chk("working_capital")), cond("Refinancing", chk("leverage")),
        cond("Bank asset quality", chk("bank_asset_quality")), cond("Bank funding", chk("bank_funding")),
        cond("Trend", met("regime", (x) => x || "History too short")), cond("ATR extension", met("extension_atr", (x) => num(x))), cond("ADTV_20D", met("adtv_20d", (x, r) => money(x, r.currency))),
        cond("Price", met("last_price", (x, r) => money(x, r.currency))),
        ...["bear", "base", "bull"].map((k) => cond(k[0].toUpperCase() + k.slice(1) + " value", (r) => (r.valuation.scenarios ? `${money(r.valuation.scenarios[k].value, r.currency)} <small>${signed(r.valuation.scenarios[k].upside)}</small>` : "n/a"))),
        cond("Data found", (r) => pct(r.forensic.completeness)), cond("Accounts", (r) => asOf(r.period)),
      ]);
    };
    view.onclick = (e) => { const b = e.target.closest("[data-drop]"); if (b) { state.compare = state.compare.filter((t) => t !== b.dataset.drop); draw().catch(fail); } };
    addCompany = (t) => { if (!state.compare.includes(t)) state.compare = [...state.compare, t].slice(0, 4); draw().catch(fail); };
    onTicket = () => draw().catch(fail); await draw();
  }

  // ---------- memo
  function markdown(src) {
    const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`(.+?)`/g, "<code>$1</code>");
    const out = [], L = src.split("\n");
    for (let i = 0; i < L.length; i++) {
      const s = L[i];
      if (/^#{1,3} /.test(s)) { const n = s.indexOf(" "); out.push(`<h${n}>${inline(s.slice(n + 1))}</h${n}>`); }
      else if (s.startsWith("> ")) out.push(`<blockquote>${inline(s.slice(2))}</blockquote>`);
      else if (s.startsWith("|")) {
        const rows = []; while (i < L.length && L[i].startsWith("|")) rows.push(L[i++].slice(1, -1).split("|").map((c) => c.trim())); i--;
        out.push(table(rows[0].map((c) => [inline(c)]), rows.slice(2).map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`)));
      } else if (s.startsWith("- ")) { const it = []; while (i < L.length && L[i].startsWith("- ")) it.push(`<li>${inline(L[i++].slice(2))}</li>`); i--; out.push(`<ul class="plain">${it.join("")}</ul>`); }
      else if (s.trim()) out.push(`<p>${inline(s)}</p>`);
    }
    return out.join("");
  }
  async function memo(t) {
    const [src, r] = await Promise.all([get(`memos/${encodeURIComponent(t)}.md`, true), detail(t)]);
    view.innerHTML = `<div class="bar-row">${picker("memo", "Open another memo", "Ticker or name")}<div class="actions"><button class="btn" id="dl" type="button">Download .md</button><button class="btn" id="pr" type="button">Print or save as PDF</button></div></div><article class="sheet memo" id="memo"></article>`;
    let full = src;
    const draw = () => {
      const e = ev(r), std = r.default.ticket;
      if (Math.abs(e.ticket - std) < 1) full = src;
      else {
        // The saved memo is written for the default ticket. Say so, and add the view for the chosen one.
        const add = `## At your ticket of ${money(e.ticket, r.currency)}\n\n**${RATINGS[e.rating][0]}**. ${e.tripped} of 3 kill-switches tripped.${e.overweight_blocked ? " Overweight is blocked by rule." : ""} Ticket is ${share(e.participation)} of ADTV_20D, ${num(e.days)} days to exit, estimated cost ${pct(e.cost, 2)}. Execution score ${score(e.market_score)}, composite ${score(e.composite)}. The rest of this memo uses the default ticket of ${money(std, r.currency)}.\n\n`;
        full = src.replace("## Scores", add + "## Scores");
      }
      $("#memo").innerHTML = markdown(full);
    };
    onTicket = draw; draw();
    $("#pr").onclick = () => window.print();
    $("#dl").onclick = () => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([full], { type: "text/markdown" })); a.download = `${t}-ic-memo.md`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
  }

  // ---------- routing
  function fail(e) {
    view.innerHTML = `<h1>This view could not load</h1><p style="margin-top:10px">${esc(e.message)}. If you opened the file directly, serve the folder instead: <code>python -m http.server -d docs</code>. If this is the live site, check the last run in the Actions tab.</p>`;
  }
  let run = 0;
  async function route() {
    const [, name = "screener", arg = ""] = location.hash.replace(/^#/, "").split("/"), id = ++run;
    onTicket = addCompany = null; view.oninput = view.onchange = view.onclick = null;
    document.querySelectorAll("[data-nav]").forEach((a) => (a.dataset.nav === (name || "screener") ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    try {
      if (name === "sheet" || name === "memo") {
        const want = decodeURIComponent(arg), t = U.rows.some((r) => r.ticker === want) ? want : state.last || (U.rows.some((r) => r.ticker === "BBRI") ? "BBRI" : U.rows[0].ticker);
        state.last = t; await (name === "sheet" ? sheet : memo)(t);
      } else if (name === "compare") await compare(arg);
      else screener();
      if (id === run) window.scrollTo(0, 0);
    } catch (e) { if (id === run) fail(e); }
  }

  async function start() {
    const root = document.documentElement, dark = () => (root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
    try { const s = localStorage.getItem("theme"); if (s) root.dataset.theme = s; } catch (_) { /* storage blocked */ }
    $("#theme").onclick = () => { root.dataset.theme = dark() ? "light" : "dark"; try { localStorage.setItem("theme", root.dataset.theme); } catch (_) { /* storage blocked */ } };
    try { U = await get("universe.json"); } catch (e) { return fail(e); }
    primary = U.markets.IDX ? "IDX" : Object.keys(U.markets)[0];
    const b = [];
    if (U.is_synthetic) b.push("Synthetic test data. These companies do not exist. The first successful refresh run replaces them.");
    else if (U.session && (new Date(U.generated_at) - new Date(U.session)) / 864e5 > 7) b.push(`Prices are from ${day(U.session, true)}. Newer ones could not be fetched.`);
    if (U.failures.length) b.push(`Could not analyse ${U.failures.map((f) => f.ticker).join(", ")}.`);
    $("#banner").innerHTML = b.map((x) => `<div>${esc(x)}</div>`).join("");
    $("#foot").textContent = `${U.session ? `Prices to ${day(U.session, true)}. ` : ""}Built ${U.generated_at.slice(0, 16).replace("T", " ")} UTC. Rule-based screen for research, not investment advice.`;
    setupTicket();
    document.body.insertAdjacentHTML("beforeend", `<datalist id="all">${U.rows.map((r) => `<option value="${esc(r.ticker)}">${esc(r.name)}</option>`).join("")}</datalist>`);
    const pick = (e) => {
      const p = e.target.dataset && e.target.dataset.pick; if (!p) return;
      // Fires on Enter, and at once when a suggestion is tapped (its value is an exact ticker without a key press).
      const tapped = e.type === "input" && !(e instanceof InputEvent && e.inputType && e.inputType.startsWith("insertText")) && U.rows.some((r) => r.ticker === e.target.value);
      if (!tapped && e.type !== "change") return;
      const r = find(e.target.value); if (!r) { if (e.target.value) { e.target.setCustomValidity("No listed company matches"); e.target.reportValidity(); e.target.setCustomValidity(""); } return; }
      e.target.value = "";
      if (p === "add") addCompany && addCompany(r.ticker); else location.hash = `#/${p}/${encodeURIComponent(r.ticker)}`;
    };
    document.addEventListener("change", pick); document.addEventListener("input", pick);
    addEventListener("hashchange", route);
    route();
  }
  start();
})();
