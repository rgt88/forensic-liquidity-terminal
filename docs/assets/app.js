(function () {
  "use strict";
  const { esc } = Charts, $ = (s, r = document) => r.querySelector(s), view = $("#view");
  const bundled = window.__BUNDLE__ || null; // only set in a single-file preview
  let U, primary, state = { ticket: 0, q: "", sector: "", flag: "", rating: "", trust: "", min: "0", sort: "traded", show: 40, anchor: null, days: 250, compare: null, last: null };
  const cache = {};

  // ---------- loading
  async function get(path, text) {
    if (bundled) { if (!(path in bundled)) throw new Error(path + " tidak ditemukan"); return bundled[path]; }
    const r = await fetch("./data/" + path, { cache: "no-cache" });
    if (!r.ok) throw new Error(`${path} gagal dimuat (${r.status})`);
    return text ? r.text() : r.json();
  }
  const detail = async (t) => cache[t] || (cache[t] = await get(`tickers/${encodeURIComponent(t)}.json`));

  // ---------- formatting, Indonesian separators and units
  const SYM = { IDR: "Rp", USD: "US$" };
  const fmt = (x, o) => x.toLocaleString("id-ID", o);
  function money(x, ccy) {
    if (x == null) return "–";
    const a = Math.abs(x), s = (x < 0 ? "-" : "") + (SYM[ccy] || ccy + " ");
    for (const [lim, suf] of [[1e12, " T"], [1e9, " M"], [1e6, " jt"]]) if (a >= lim) return s + fmt(a / lim, { maximumSignificantDigits: 3 }) + suf;
    return s + fmt(a, { maximumFractionDigits: a < 10 ? 2 : 0 });
  }
  const compact = (x) => { for (const [l, s] of [[1e12, " T"], [1e9, " M"], [1e6, " jt"], [1e3, " rb"]]) if (Math.abs(x) >= l) return fmt(x / l, { maximumSignificantDigits: 3 }) + s; return fmt(x, { maximumSignificantDigits: 3 }); };
  const num = (x, d = 1) => (x == null ? "–" : fmt(x, { minimumFractionDigits: d, maximumFractionDigits: d }));
  const pct = (x, d = 0) => (x == null ? "–" : num(x * 100, d) + "%");
  const share = (x) => (x == null ? "–" : x < 0.001 ? "Di bawah 0,1%" : x > 9.995 ? fmt(Math.round(x)) + "x" : x > 1.995 ? num(x) + "x" : pct(x, x < 0.1 ? 1 : 0));
  const signed = (x) => (x == null ? "–" : (x > 0 ? "+" : "") + pct(x));
  const score = (x) => (x == null ? "–" : Math.round(x));
  const howLong = (d) => (d == null ? "–" : d < 1 ? "< 1 hari" : d < 60 ? `${Math.ceil(d)} hari` : `${fmt(Math.round(d / 21))} bulan`);
  const day = (s, full) => new Date(s + "T00:00:00Z").toLocaleDateString("id-ID", { timeZone: "UTC", day: "numeric", month: "short", ...(full ? { year: "numeric" } : {}) });
  const asOf = (p) => (!p ? "Tidak ada laporan" : p.label + (p.current ? "" : ", sudah lama"));
  const NAMES = { KS_CASH_DIVERGENCE: "Arus kas", KS_GOVERNANCE_OVERRIDE: "Tata kelola", KS_LIQUIDITY_TRAP: "Likuiditas" };
  const STATES = { tripped: "Menyala", clear: "Aman", not_assessed: "Belum dinilai" };
  const RATINGS = { OVERWEIGHT: ["Menarik", "M5 0L10 9H0Z"], NEUTRAL: ["Netral", "M0 1H10V8H0Z"], UNDERWEIGHT: ["Kurang menarik", "M5 9L0 0H10Z"], "NOT RATED": ["Belum dinilai", "M0 4H10V5.5H0Z"] };
  const CHECKS = { pass: "Baik", warn: "Waspada", fail: "Buruk", missing: "Data kosong", not_applicable: "Tidak dipakai" };
  const TRUST = { tinggi: "Tinggi", sedang: "Sedang", rendah: "Rendah" };
  const CASES = { bear: "Pesimis", base: "Wajar", bull: "Optimis" };

  // ---------- ticket
  const fxOf = (m) => U.fx_price_per_usd[m];
  /** The control is in the first market's currency. Other markets get the same USD amount. */
  function ticketFor(r) {
    if (r.market === primary) return state.ticket;
    const a = fxOf(primary), b = fxOf(r.market);
    return a && b ? (state.ticket / a) * b : U.markets[r.market].default_ticket;
  }
  const ev = (r) => Model.evaluateTicket(r, ticketFor(r), U.config);

  let onTicket = null, addCompany = null;
  function setupTicket() {
    const m = U.markets[primary], [lo, hi] = m.ticket_range, sl = $("#slider");
    const toPos = (v) => (Math.log(v / lo) / Math.log(hi / lo)) * 1000;
    const fromPos = (p) => { const v = lo * Math.pow(hi / lo, p / 1000), k = Math.pow(10, Math.floor(Math.log10(v)) - 1); return Math.round(v / k) * k; };
    $("#presets").innerHTML = m.standard_tickets.map((t) => `<button type="button" data-t="${t}">${money(t, m.currency).replace("Rp", "")}</button>`).join("");
    const paint = () => {
      $("#ticket-out").innerHTML = `<small class="lead">Jual</small> ${money(state.ticket, m.currency)}`;
      sl.setAttribute("aria-valuetext", money(state.ticket, m.currency));
      document.querySelectorAll("#presets button").forEach((b) => b.setAttribute("aria-pressed", +b.dataset.t === state.ticket));
    };
    const set = (v, move) => { state.ticket = v; if (move) sl.value = toPos(v); paint(); if (onTicket) onTicket(); };
    sl.oninput = () => set(fromPos(+sl.value), false);
    $("#presets").onclick = (e) => { const b = e.target.closest("button"); if (b) set(+b.dataset.t, true); };
    state.ticket = m.default_ticket; sl.value = toPos(state.ticket); paint();
    $("#ticket").hidden = false;
  }

  // ---------- pieces
  function breaker(k, size = 26) {
    const s = k.state, t = `${NAMES[k.id]}: ${STATES[s]}`;
    const lever = s === "clear" ? `<rect class="up" x="6" y="6" width="14" height="14" rx="2"/>` : s === "tripped" ? `<rect class="down" x="6" y="22" width="14" height="14" rx="2"/>` : `<rect class="unk" x="6.5" y="14.5" width="13" height="13" rx="2"/>`;
    return `<svg class="breaker ${s}" width="${size}" height="${size * 1.6}" viewBox="0 0 26 42" role="img" aria-label="${t}"><title>${t}</title><rect class="case" x="1" y="1" width="24" height="40" rx="4"/><rect class="slot" x="4" y="4" width="18" height="34" rx="2"/>${lever}</svg>`;
  }
  const rating = (e) => { const [n, d] = RATINGS[e.rating]; return `<span class="rating"><svg width="10" height="9" aria-hidden="true"><path d="${d}" fill="currentColor"/></svg>${n}</span>`; };
  function meter(e) {
    const c = U.config.market, full = c.participation_kill * 1.6, p = e.participation, w = p == null ? 100 : Math.min(100, (p / full) * 100);
    const cls = p == null || p > c.participation_kill ? "over" : p > c.participation_warn ? "warn" : "";
    const word = p == null ? "Tidak ada transaksi" : p > c.participation_kill ? "sulit dijual" : p > c.participation_warn ? "harga bisa terdorong" : "mudah dijual";
    return `<div class="meter"><div class="bar"><i class="${cls}" style="width:${w}%"></i><b style="left:${(c.participation_warn / full) * 100}%"></b><b style="left:${(c.participation_kill / full) * 100}%"></b></div>${p == null ? "" : share(p)} <small>${word}</small></div>`;
  }
  const trust = (l) => `<span class="trust ${l}"><i></i><i></i><i></i> ${TRUST[l]}</span>`;
  const options = (list, cur) => list.map(([v, t]) => `<option value="${esc(v)}"${String(v) === String(cur) ? " selected" : ""}>${esc(t)}</option>`).join("");
  // A native select with 900 companies is unusable on a phone, so this is a text box with suggestions.
  const picker = (route, label) => `<label class="sub">${label}<br><input type="search" list="all" data-pick="${route}" placeholder="Kode atau nama" autocomplete="off" autocapitalize="characters" enterkeyhint="go"></label>`;
  function find(text) {
    const q = text.trim().toUpperCase(); if (!q) return null;
    return U.rows.find((r) => r.ticker === q.split(/[\s,]/)[0]) || U.rows.find((r) => r.name.toUpperCase().includes(q)) || null;
  }
  const table = (head, rows, cls = "") => `<div class="scroll"><table class="${cls}"><thead><tr>${head.map(([t, n]) => `<th scope="col"${n ? ' class="num"' : ""}>${t}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
  const list = (a) => `<ul class="plain">${a.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;

  // ---------- saring
  const SORTS = {
    traded: ["Paling ramai", (a, b) => (b.r.market_data.metrics.adtv_20d || 0) - (a.r.market_data.metrics.adtv_20d || 0)],
    composite: ["Skor gabungan tertinggi", (a, b) => (b.e.composite ?? -1) - (a.e.composite ?? -1)],
    forensic: ["Laporan terlemah", (a, b) => (a.r.forensic.score ?? 101) - (b.r.forensic.score ?? 101)],
    tripped: ["Sakelar terbanyak menyala", (a, b) => b.e.tripped - a.e.tripped || (a.r.forensic.score ?? 101) - (b.r.forensic.score ?? 101)],
    impact: ["Paling sulit dijual", (a, b) => (b.e.participation ?? 1e9) - (a.e.participation ?? 1e9)],
    upside: ["Selisih nilai wajar terbesar", (a, b) => up(b.r) - up(a.r)],
    ticker: ["Kode", (a, b) => a.r.ticker.localeCompare(b.r.ticker)],
  };
  const up = (r) => (r.valuation.scenarios && !r.valuation.fallback ? r.valuation.scenarios.base.upside : -9);
  const why = (r, e) => (e.rating === "NOT RATED" ? (r.period && !r.period.current ? "Laporan terlalu lama" : "Data tidak cukup") : e.capped ? (e.overweight_blocked ? "Ditahan sakelar" : "Ditahan, data terbatas") : "");
  function saring() {
    const sectors = [...new Set(U.rows.map((r) => r.sector))].sort();
    view.innerHTML = `<h1 hidden>Saring emiten</h1><p class="lede" id="lede" aria-live="polite"></p>
      <div class="filters">
        <label>Cari<input type="search" data-k="q" placeholder="Kode atau nama" value="${esc(state.q)}"></label>
        <label>Rating<select data-k="rating">${options([["", "Semua"], ...Object.entries(RATINGS).map(([k, v]) => [k, v[0]])], state.rating)}</select></label>
        <label>Sektor<select data-k="sector">${options([["", "Semua"], ...sectors.map((s) => [s, s])], state.sector)}</select></label>
        <label>Tanda bahaya<select data-k="flag">${options([["", "Semua"], ["none", "Tidak ada yang menyala"], ["1", "Minimal satu menyala"], ["2", "Dua atau lebih"], ["KS_CASH_DIVERGENCE", "Arus kas menyala"], ["KS_LIQUIDITY_TRAP", "Likuiditas menyala"], ["KS_GOVERNANCE_OVERRIDE", "Tata kelola menyala"], ["listed", "Kepemilikan terkonsentrasi"]], state.flag)}</select></label>
        <label>Keyakinan data<select data-k="trust">${options([["", "Semua"], ["tinggi", "Tinggi"], ["sedang", "Sedang"], ["rendah", "Rendah"]], state.trust)}</select></label>
        <label>Skor laporan<select data-k="min">${options([["0", "Semua"], ["40", "40 ke atas"], ["60", "60 ke atas"], ["80", "80 ke atas"]], state.min)}</select></label>
        <label>Urutkan<select data-k="sort">${options(Object.entries(SORTS).map(([k, v]) => [k, v[0]]), state.sort)}</select></label>
      </div><p class="sub" id="count" style="margin-bottom:8px"></p><div class="sheet" id="rows"></div><div id="more"></div>
      <p class="sub" style="margin-top:12px">Urutan sakelar: arus kas, tata kelola, likuiditas. Tuas di atas berarti aman, merah di bawah berarti menyala, garis putus-putus berarti belum dinilai. <a href="#/panduan">Cara baca selengkapnya</a>${bundled ? "" : ' atau <a href="data/universe.csv" download>unduh CSV</a>'}.</p>`;
    const draw = () => {
      const all = U.rows.map((r) => ({ r, e: ev(r) }));
      const priced = all.filter((x) => x.r.market_data.ok).length, clear = all.filter((x) => x.e.liquidity.state === "clear").length;
      $("#lede").textContent = `Menjual ${money(state.ticket, U.markets[primary].currency)} dalam sehari masih wajar di ${clear} dari ${priced} emiten.`;
      const rows = all.filter(({ r, e }) => (!state.q || (r.ticker + " " + r.name).toLowerCase().includes(state.q.toLowerCase())) && (!state.sector || r.sector === state.sector)
          && (!state.flag || (state.flag === "listed" ? r.listed : state.flag === "none" ? e.tripped === 0 : /^\d$/.test(state.flag) ? e.tripped >= +state.flag : e.switches.some((k) => k.id === state.flag && k.state === "tripped")))
          && (!state.rating || e.rating === state.rating) && (!state.trust || r.trust === state.trust)
          && (+state.min === 0 || (r.forensic.score ?? -1) >= +state.min)).sort(SORTS[state.sort][1]);
      const rated = all.filter((x) => x.e.rating !== "NOT RATED").length, rest = rows.length - state.show;
      $("#count").textContent = `${rows.length} dari ${all.length} emiten. ${rated} punya rating.`;
      $("#more").innerHTML = rest > 0 ? `<button class="btn" type="button" data-more style="margin-top:12px">Tampilkan ${Math.min(40, rest)} lagi</button>` : "";
      $("#rows").innerHTML = rows.length ? `<table class="radar"><thead><tr><th scope="col"><button data-s="ticker">Emiten</button></th><th scope="col">Rating</th><th scope="col"><button data-s="tripped">Sakelar</button></th><th scope="col" class="num"><button data-s="forensic">Laporan</button></th><th scope="col" class="num">Likuiditas</th><th scope="col"><button data-s="impact">Porsi transaksi sehari</button></th><th scope="col" class="num"><button data-s="upside">Nilai wajar</button></th><th scope="col" class="opt">Keyakinan data</th></tr></thead><tbody>` + rows.slice(0, state.show).map(({ r, e }) => {
        const v = r.valuation, u = v.scenarios ? v.scenarios.base.upside : null;
        return `<tr class="${e.overweight_blocked ? "hot" : ""}"><td class="who"><a href="#/emiten/${encodeURIComponent(r.ticker)}">${esc(r.ticker)}</a><small>${esc(r.name)}${r.stale ? `. Terakhir ditransaksikan ${day(r.market_data.metrics.last_date, true)}` : ""}</small></td>
          <td class="rate">${rating(e)}<span class="tag">${why(r, e)}</span><span class="tag">${esc(asOf(r.period))}</span></td><td class="trio-cell"><div class="trio">${e.switches.map((k) => breaker(k)).join("")}</div></td>
          <td class="num m" data-l="Skor laporan">${score(r.forensic.score)}</td><td class="num m" data-l="Skor likuiditas">${score(e.market_score)}</td><td class="imp">${meter(e)}</td>
          <td class="num m" data-l="Nilai wajar"><span class="${v.fallback || u == null ? "" : u > 0 ? "up" : "dn"}">${signed(u)}</span>${v.fallback ? " <small>kasar</small>" : ""}</td><td class="m" data-l="Data">${trust(r.trust)}</td></tr>`;
      }).join("") + "</tbody></table>" : `<p class="empty">Tidak ada emiten yang cocok. Kembalikan salah satu saringan ke "Semua".</p>`;
    };
    view.oninput = view.onchange = (e) => { const k = e.target.dataset.k; if (k && state[k] !== e.target.value) { state[k] = e.target.value; state.show = 40; draw(); } };
    view.onclick = (e) => { if (e.target.closest("[data-more]")) { state.show += 40; draw(); return; } const b = e.target.closest("[data-s]"); if (b) { state.sort = b.dataset.s; $("[data-k=sort]").value = state.sort; draw(); } };
    onTicket = draw; draw();
  }

  // ---------- plain-language summary
  function ringkas(r, e) {
    const S = r.forensic.series, now = S[S.length - 1], sc = r.statement_currency, out = [], v = r.valuation, by = (...ids) => r.forensic.checks.find((c) => ids.includes(c.id) && !["missing", "not_applicable"].includes(c.status));
    if (!now || !r.period) out.push(["Laporan", "Tidak ada angka keuangan di sumber data. Yang bisa dilihat hanya harga dan likuiditasnya."]);
    else {
      const prev = S.slice(0, -1).reverse().find((x) => x.net_income != null && new Date(now.end) - new Date(x.end) > 2e10), ni = now.net_income;
      let t = ni == null ? "Angka labanya tidak ditemukan" : ni > 0 ? `Untung ${money(ni, sc)}` : `Rugi ${money(-ni, sc)}`;
      t += ` (${now.period})`;
      if (ni != null && prev) t += prev.net_income <= 0 ? (ni > 0 ? `, berbalik dari rugi di ${prev.period}` : `, dari rugi ${money(-prev.net_income, sc)} di ${prev.period}`) : ni > 0 ? `, ${ni >= prev.net_income ? "naik" : "turun"} ${pct(Math.abs(ni / prev.net_income - 1))} dari ${prev.period}` : `, dari untung ${money(prev.net_income, sc)} di ${prev.period}`;
      out.push(["Laba", t + "." + (r.period.current ? "" : " Laporan ini sudah lama.")]);
    }
    const cash = by("cash_conversion", "basic_cash"), debt = by("leverage", "basic_debt", "fin_leverage", "bank_capital", "fin_capital");
    if (cash) out.push(["Uang tunai", { pass: "Labanya benar-benar masuk sebagai uang tunai.", warn: "Sebagian laba belum masuk sebagai uang tunai.", fail: "Labanya tidak masuk sebagai uang tunai. Baca laporannya sebelum percaya angka laba." }[cash.status].replace(/^Laba.*/, (m) => (now && now.net_income <= 0 ? cash.detail : m)).replace(/^Sebagian.*/, (m) => (now && now.net_income <= 0 ? cash.detail : m))]);
    if (r.model === "bank") { const n = by("bank_asset_quality"); out.push(["Kredit macet", n ? n.detail + { pass: " Masih rendah.", warn: " Mulai tinggi.", fail: " Tinggi." }[n.status] : "NPL belum ada di sumber data, jadi mutu kreditnya belum bisa dinilai."]); }
    if (debt) out.push([debt.id === "bank_capital" || debt.id === "fin_capital" || (debt.id === "basic_debt" && r.model !== "corporate") ? "Modal" : "Utang", debt.detail + (debt.id === "bank_capital" && /CAR \d/.test(debt.detail) ? { pass: " Kuat.", warn: " Cukup.", fail: " Lemah." }[debt.status] : "")]);
    const i = v.implied, parts = [["pe", "P/E"], ["pb", "P/B"]].filter(([k]) => i[k] != null).map(([k, n]) => `${n} ${num(i[k])}x`);
    if (parts.length) out.push(["Harga", `Dihargai ${parts.join(" dan ")}. ` + (v.scenarios ? (v.fallback ? `Dibanding P/B emiten sejenis, nilainya sekitar ${money(v.scenarios.base.value, r.currency)}. Ini patokan kasar.` : `Hitungan nilai wajarnya ${money(v.scenarios.base.value, r.currency)}, ${v.scenarios.base.upside >= 0 ? "di atas" : "di bawah"} harga sekarang.`) : "Nilai wajarnya tidak dihitung.")]);
    if (r.market_data.ok) out.push(["Jual beli", e.participation == null ? "Tidak ada transaksi dalam 20 hari terakhir. Sahamnya praktis tidak bisa dijual." : `Menjual ${money(e.ticket, r.currency)} setara ${share(e.participation).toLowerCase()} dari transaksi sehari: ${e.participation > U.config.market.participation_kill ? "sulit, harga bisa jatuh" : e.participation > U.config.market.participation_warn ? "bisa, tetapi harga dapat terdorong" : "mudah"}.`]);
    if (r.concentration_pct != null) out.push(["Pemilik", `Masuk daftar kepemilikan terkonsentrasi BEI. Pemegang teratas menguasai ${num(r.concentration_pct)}%.`]);
    return out;
  }
  function verdict(r, e) {
    const s = e.rating;
    if (s === "NOT RATED") return r.period && !r.period.current ? "Laporan terbarunya terlalu lama untuk menilai kondisi sekarang." : !r.market_data.ok ? "Data transaksinya tidak cukup." : "Angka keuangannya tidak cukup untuk dinilai. Ini bukan berarti sahamnya jelek.";
    if (e.capped) return e.overweight_blocked ? "Skornya cukup untuk Menarik, tetapi ditahan karena dua sakelar atau lebih menyala." : "Skornya cukup untuk Menarik, tetapi ditahan karena datanya terbatas.";
    const u = r.valuation.scenarios && !r.valuation.fallback ? r.valuation.scenarios.base.upside : null, c = U.config.rating;
    if (s === "UNDERWEIGHT") return e.composite < c.underweight_score ? "Skor gabungannya rendah." : "Harganya jauh di atas hitungan nilai wajar.";
    if (s === "OVERWEIGHT") return "Laporannya sehat, bisa dijual, dan harganya di bawah hitungan nilai wajar.";
    return u == null ? "Tidak ada tanda buruk yang menonjol, tetapi nilai wajarnya belum bisa dipastikan." : e.composite < c.overweight_score ? "Skornya belum cukup tinggi." : "Harganya dekat dengan hitungan nilai wajar.";
  }

  // ---------- emiten
  async function emiten(t) {
    const r = await detail(t), md = r.market_data, m = md.metrics, v = r.valuation, L = r.lineage, ccy = r.currency, S = r.forensic.series, sc = r.statement_currency, co = r.model === "corporate";
    const R = [...S].reverse(); // newest first: on a phone the last columns are off screen
    const line = (name, f) => `<tr><th scope="row">${name}</th>${R.map((s) => `<td class="num">${f(s)}</td>`).join("")}</tr>`;
    view.innerHTML = `<div class="bar-row">${picker("emiten", "Buka emiten lain")}<div class="actions"><a class="btn" href="#/memo/${encodeURIComponent(t)}">Buka memo</a></div></div>
      <div class="head"><div><h1>${esc(r.ticker)}</h1><p>${esc(r.name)}. ${esc(r.sector_label)}.</p></div>
        <div class="price">${m.last_price ? `<b>${money(m.last_price, ccy)}</b><br><span class="sub">Penutupan ${day(m.last_date, true)}</span>` : ""}</div></div>
      <div id="live"></div>
      <section><h2>Harga dan tren</h2><div class="sheet body">${md.ok ? `
        <div class="bar-row"><label class="sub">Rentang<br><select id="days">${options([[63, "3 bulan"], [125, "6 bulan"], [250, "1 tahun"]], state.days)}</select></label>
        <label class="sub">VWAP dihitung sejak<br><select id="anchor">${options(Object.entries(r.chart.avwap).map(([k, a]) => [k, `${k} (${day(a.date, true)})`]), state.anchor)}</select></label></div>
        <div class="legend">${Charts.LINES.map(([, n, c]) => `<span><i style="background:var(${c})"></i>${n}</span>`).join("")}<span><i class="box vol"></i>Volume, per hari di bawah dan per harga di kanan</span></div><div class="plot" id="price"></div>
        ${table([["Ukuran"], ["Sekarang", 1]], [["Tren", { Uptrend: "Naik", Downtrend: "Turun", Mixed: "Campuran" }[m.regime] || "Data terlalu pendek"], ["Perubahan harga 60 hari", signed(m.return_60d)], ["Transaksi rata-rata sehari", money(m.adtv_20d, ccy)], ["Volume terakhir dibanding biasanya", num(m.rvol) + "x"], ["Jarak dari rata-rata 20 hari", num(m.extension_atr) + " ATR"]].map(([k, x]) => `<tr><td>${k}</td><td class="num">${x}</td></tr>`))}
        ${md.pump_signals.length ? `<h3 style="margin:16px 0 6px">${md.is_pump ? "Harga dan volume melonjak bersamaan" : "Ada tanda lonjakan, belum sampai batas bahaya"}</h3>${list(md.pump_signals)}` : ""}` : `<p>${esc(md.reason)}</p>`}</div></section>
      <section><h2>Kalau mau menjual</h2><div class="sheet" id="sim"></div></section>
      <section><h2>Uji laporan keuangan</h2><div class="sheet">${table([["Uji"], ["Hasil"], ["Temuan"]], r.forensic.checks.map((c) => `<tr><td>${esc(c.label)}</td><td><span class="st ${c.status}">${CHECKS[c.status]}</span></td><td>${esc(c.detail)}</td></tr>`), "stack")}</div></section>
      ${S.length ? `<section class="two"><div><h2>Laba dan uang tunai</h2><div class="sheet body"><div class="legend"><span><i class="box" style="background:var(--s1)"></i>Laba bersih</span><span><i class="box" style="background:var(--s2)"></i>Kas dari operasi</span></div><div class="plot" id="cash"></div><p class="sub">${co ? "Pada usaha yang sehat, batang oranye menyusul batang biru." : "Untuk bank dan perusahaan keuangan, kas operasi ikut berisi simpanan dan pinjaman, jadi jangan dibandingkan dengan laba."}</p></div></div>
        ${co && S.some((s) => s.accrual_ratio != null) ? `<div><h2>Laba di atas kertas</h2><div class="sheet body"><div class="plot" id="accr"></div><p class="sub">Laba yang belum menjadi kas, dibanding aset. Makin tinggi makin perlu dicurigai.</p></div></div>` : ""}</section>
      <section><h2>Angka keuangan</h2><div class="sheet">${table([["Pos"], ...R.map((s) => [esc(s.period), 1])], [
        line("Pendapatan", (s) => money(s.revenue, sc)), line("Laba bersih", (s) => money(s.net_income, sc)), line("Kas dari operasi", (s) => money(s.cfo, sc)),
        ...(co ? [line("Arus kas bebas", (s) => money(s.fcf, sc)), line("Kas operasi dibanding laba", (s) => (s.cash_conversion == null ? "–" : num(s.cash_conversion, 2) + "x")), line("Lama tagihan dibayar (hari)", (s) => num(s.dso, 0)), line("Lama persediaan terjual (hari)", (s) => num(s.dio, 0)),
          line("Utang jatuh tempo setahun", (s) => money(s.short_term_debt, sc)), line("Utang jangka panjang", (s) => money(s.long_term_debt, sc))] : []),
        line("Kas", (s) => money(s.cash, sc))])}</div></section>` : ""}
      <section><h2>Asal data</h2><div class="sheet body"><p>Sumber: ${esc(L.source)}${L.fetched_at ? `, diambil ${day(L.fetched_at.slice(0, 10), true)}` : ""}. Angka terbaru: ${esc(L.latest_period || "tidak ada")}.</p>
        ${L.gaps.length ? `<p style="margin-top:8px">Tidak ditemukan: ${esc(L.gaps.join(", "))}.</p>` : ""}${L.notes.length ? `<div style="margin-top:8px">${list(L.notes)}</div>` : ""}
        ${L.overrides.length ? `<h3 style="margin:14px 0 4px">Angka tambahan dari luar Yahoo</h3><ul class="plain">${[...L.overrides].reverse().map((o) => { const u = (o.source.match(/https?:\/\/\S+/) || [])[0]; return `<li>${esc({ npl_gross: "NPL", car: "CAR", ldr: "LDR" }[o.field] || o.field)} ${esc(o.period)}: <strong>${Math.abs(o.new) < 2 ? pct(o.new, 1) : compact(o.new)}</strong>. ${esc(o.source.replace(u || "", "").trim())}${u ? ` <a href="${esc(u)}" rel="noopener">buka sumber</a>` : ""}${/^Claude/.test(o.reviewed_by) ? ". Dari berita, belum dicocokkan ke laporan resmi" : ""}</li>`; }).join("")}</ul>` : ""}</div></section>`;

    const live = () => {
      const e = ev(r), now = ticketFor(r);
      const reasons = (k) => (k.reasons.length ? k.reasons.join(" ") : "Tidak ada pemicu.") + (k.id === "KS_GOVERNANCE_OVERRIDE" && r.governance_warnings.length ? " Catatan: " + r.governance_warnings.join(" ") : "");
      const bar = (n, x) => `<span>${n}</span><span class="track"><i style="width:${x || 0}%"></i></span><b>${score(x)}</b>`;
      $("#live").innerHTML = `<div class="verdict first"><div>${rating(e)}<p>${esc(verdict(r, e))}</p>
          <div class="scores">${bar("Laporan", r.forensic.score)}${bar("Likuiditas", e.market_score)}${bar("Gabungan", e.composite)}</div>
          <p class="sub" style="margin-top:12px">Keyakinan data: ${trust(r.trust.level)}<br>${esc(r.trust.why)}</p></div>
          <dl class="plainly">${ringkas(r, e).map(([k, x]) => `<div><dt>${k}</dt><dd>${esc(x)}</dd></div>`).join("")}</dl></div>
        <div class="board ${e.tripped ? "live" : ""}">${e.switches.map((k) => `<div class="${k.state === "tripped" ? "on" : ""}">${breaker(k, 44)}<div><h3>${NAMES[k.id]}</h3><strong>${STATES[k.state]}</strong><p>${esc(reasons(k))}</p></div></div>`).join("")}</div>
        <section style="margin-top:26px"><h2>Kisaran nilai per saham</h2><div class="sheet body">${v.scenarios ? `<div class="plot" id="range"></div><p class="sub">${v.fallback ? "Cara cadangan: harga emiten sejenis dibanding modalnya. Tidak memengaruhi rating." : "Kisaran kasar, bukan target harga."} Skenario pesimis bukan batas bawah harga.</p>
          <details><summary>Cara menghitungnya</summary><p>${esc(v.method)}. ${esc(Object.entries(v.assumptions).map(([k, x]) => `${k} ${typeof x === "number" ? (x < 1 && !k.startsWith("P/B") ? pct(x, 1) : num(x, k.startsWith("P/B") ? 2 : 1) + "x") : x}`).join(", "))}.</p>${v.notes.length ? list(v.notes) : ""}</details>` : `<p>Tidak dihitung. ${esc(v.reason)}</p>`}
          ${v.implied.roe_priced_in != null && v.scenarios && !v.fallback ? `<p class="sub">Harga sekarang wajar kalau ROE-nya ${pct(v.implied.roe_priced_in, 1)}. ROE terakhir ${pct(v.implied.roe, 1)}.</p>` : ""}</div></section>`;
      if (v.scenarios) Charts.range($("#range"), v.scenarios, m.last_price, (x) => money(x, ccy), CASES);
      if (!md.ok) { $("#sim").innerHTML = `<p class="body">${esc(md.reason)}</p>`; return; }
      const std = U.markets[r.market].standard_tickets, set = [...new Set([...std, now])].sort((a, b) => a - b);
      $("#sim").innerHTML = table([["Nilai jual"], ["Porsi harian"], ["Lama jual"], ["Biaya", 1]], set.map((x) => {
        const k = Model.evaluateTicket(r, x, U.config), cur = x === now;
        return `<tr class="${cur ? "now-row" : ""}"><td><b>${money(x, ccy)}</b>${cur ? "<br><small>Pilihan Anda</small>" : ""}</td><td>${meter(k)}</td><td>${howLong(k.days)}</td><td class="num">${k.cost == null ? "–" : `${pct(k.cost, 2)}<br><small>${money(k.cost * x, ccy)}</small>`}</td></tr>`;
      })) + `<p class="sub" style="padding:10px 14px">Lama jual dihitung kalau Anda mengambil ${pct(U.config.market.max_daily_participation)} dari transaksi harian. Biaya adalah perkiraan harga yang terdorong turun akibat jualan Anda, belum termasuk komisi dan pajak.</p>`;
    };
    onTicket = live; live();
    if (md.ok) {
      if (!r.chart.avwap[state.anchor]) state.anchor = Object.keys(r.chart.avwap)[0];
      const draw = () => { const old = $("#price"), el = old.cloneNode(false); old.replaceWith(el); Charts.price(el, r.chart, { days: +state.days, anchor: state.anchor, fmt: (x) => fmt(x, { maximumFractionDigits: x < 10 ? 2 : 0 }), compact, day, label: `Grafik harga ${t} dengan rata-rata bergerak, VWAP, dan volume per harga. Pakai tombol panah untuk membaca nilainya.` }); };
      $("#days").onchange = (e) => { state.days = e.target.value; draw(); };
      $("#anchor").onchange = (e) => { state.anchor = e.target.value; draw(); };
      draw();
    }
    if (S.length) {
      const short = S.map((s) => s.period.replace("12 bln s.d. ", ""));
      Charts.columns($("#cash"), short, [{ name: "Laba bersih", color: "--s1", values: S.map((s) => s.net_income) }, { name: "Kas dari operasi", color: "--s2", values: S.map((s) => s.cfo) }], { fmt: (x) => (x === 0 ? "0" : money(x, sc)), label: "Laba bersih dan kas operasi per periode. Angkanya ada di tabel angka keuangan." });
      if ($("#accr")) Charts.columns($("#accr"), short, [{ name: "Laba di atas kertas", color: "--s1", values: S.map((s) => s.accrual_ratio) }], { fmt: (x) => pct(x, Math.abs(x) < 0.1 && x !== 0 ? 1 : 0), refs: [[U.config.forensic.accrual_warn, "Waspada di atas " + pct(U.config.forensic.accrual_warn)], [U.config.forensic.accrual_fail, "Buruk di atas " + pct(U.config.forensic.accrual_fail)]], label: "Rasio akrual per periode" });
    }
  }

  // ---------- bandingkan
  async function banding(arg) {
    const known = (arg || "").split(",").map(decodeURIComponent).filter((t) => U.rows.some((r) => r.ticker === t));
    if (known.length) state.compare = known.slice(0, 4);
    if (!state.compare) state.compare = ["BBRI", "BRIS", "BMRI"].filter((t) => U.rows.some((r) => r.ticker === t));
    if (!state.compare.length) state.compare = U.rows.slice(0, 3).map((r) => r.ticker);
    view.innerHTML = `<h1 style="margin-bottom:14px">Bandingkan emiten</h1><div class="bar-row">${picker("add", "Tambah emiten")}<div class="actions" id="chips"></div></div><div class="sheet" id="cmp"></div><p class="sub" style="margin-top:10px">Maksimal empat. Ketuk kode di atas untuk menghapusnya.</p>`;
    const draw = async () => {
      const recs = await Promise.all(state.compare.map(detail));
      if (!$("#cmp")) return;
      $("#chips").innerHTML = state.compare.map((t) => `<button class="btn" type="button" data-drop="${esc(t)}" aria-label="Hapus ${esc(t)}">${esc(t)} \u00d7</button>`).join("");
      $("[data-pick=add]").disabled = state.compare.length >= 4;
      if (!recs.length) { $("#cmp").innerHTML = `<p class="empty">Tambahkan emiten di atas.</p>`; return; }
      const E = recs.map(ev), chk = (...ids) => (r) => { const c = r.forensic.checks.find((x) => ids.includes(x.id)); return c ? `<span class="st ${c.status}">${CHECKS[c.status]}</span>` : "–"; };
      const cond = (label, f) => `<tr><th scope="row">${label}</th>${recs.map((r, i) => `<td>${f(r, E[i])}</td>`).join("")}</tr>`;
      const last = (r) => r.forensic.series[r.forensic.series.length - 1] || {}, imp = (k) => (r) => (r.valuation.implied[k] == null ? "–" : num(r.valuation.implied[k]) + "x");
      $("#cmp").innerHTML = table([["Ukuran"], ...recs.map((r) => [`<a href="#/emiten/${encodeURIComponent(r.ticker)}">${esc(r.ticker)}</a><br>${esc(r.name)}`])], [
        cond("Rating", (r, e) => rating(e)), cond("Sakelar", (r, e) => `<div class="trio">${e.switches.map((k) => breaker(k)).join("")}</div>`), cond("Keyakinan data", (r) => trust(r.trust.level)),
        cond("Harga", (r) => (r.market_data.metrics.last_price ? money(r.market_data.metrics.last_price, r.currency) : "–")), cond("P/E", imp("pe")), cond("P/B", imp("pb")),
        cond("Laba bersih", (r) => money(last(r).net_income, r.statement_currency)), cond("Periode angka", (r) => esc(asOf(r.period))),
        cond("Skor laporan", (r) => score(r.forensic.score)), cond("Skor likuiditas", (r, e) => score(e.market_score)), cond("Skor gabungan", (r, e) => score(e.composite)),
        cond("Laba jadi uang tunai", chk("cash_conversion", "basic_cash")), cond("Laba di atas kertas", chk("accruals")), cond("Piutang dan persediaan", chk("working_capital")), cond("Utang", chk("leverage", "fin_leverage", "basic_debt")), cond("Kredit macet", chk("bank_asset_quality")),
        cond("Porsi transaksi sehari", (r, e) => meter(e)), cond("Lama jual", (r, e) => howLong(e.days)),
        ...Object.entries(CASES).map(([k, n]) => cond(`Nilai ${n.toLowerCase()}`, (r) => (r.valuation.scenarios ? `${money(r.valuation.scenarios[k].value, r.currency)} <small>${signed(r.valuation.scenarios[k].upside)}${r.valuation.fallback ? ", kasar" : ""}</small>` : "–"))),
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
    view.innerHTML = `<div class="bar-row">${picker("memo", "Buka memo lain")}<div class="actions"><button class="btn" id="dl" type="button">Unduh .md</button><button class="btn" id="pr" type="button">Cetak atau simpan PDF</button></div></div><article class="sheet memo" id="memo"></article>`;
    let full = src;
    const draw = () => {
      const e = ev(r), std = r.default.ticket;
      if (Math.abs(e.ticket - std) < 1) full = src;
      else {
        // The saved memo is written for the default amount. Say so, and add the view for the chosen one.
        const add = `## Untuk nilai jual ${money(e.ticket, r.currency)}\n\n**${RATINGS[e.rating][0]}**. ${e.tripped} dari 3 sakelar menyala. Porsinya ${share(e.participation)} dari transaksi sehari, lama jual ${howLong(e.days)}. Bagian lain memo ini memakai nilai jual ${money(std, r.currency)}.\n\n`;
        full = src.replace("## Skor", add + "## Skor");
      }
      $("#memo").innerHTML = markdown(full);
    };
    onTicket = draw; draw();
    $("#pr").onclick = () => window.print();
    $("#dl").onclick = () => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([full], { type: "text/markdown" })); a.download = `${t}-memo.md`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
  }

  // ---------- cara baca
  function panduan() {
    const c = U.config, sw = (s) => breaker({ id: "KS_CASH_DIVERGENCE", state: s }, 34);
    view.innerHTML = `<article class="sheet memo"><h1>Cara baca</h1>
      <p>Situs ini menjawab tiga pertanyaan untuk tiap emiten: apakah laporan keuangannya bisa dipercaya, apakah sahamnya mudah dijual, dan apakah harganya wajar. Semua dihitung otomatis dari aturan tetap. Ini bukan nasihat investasi.</p>
      <h2>Rating</h2>${table([["Rating"], ["Artinya"]], [["OVERWEIGHT", "Laporannya sehat, bisa dijual, dan harganya minimal 15% di bawah hitungan nilai wajar."], ["NEUTRAL", "Tidak ada alasan kuat ke dua arah, atau datanya terbatas."], ["UNDERWEIGHT", "Skornya rendah, atau harganya jauh di atas hitungan nilai wajar."], ["NOT RATED", "Datanya kurang atau terlalu lama. Bukan berarti jelek."]].map(([k, x]) => `<tr><td>${rating({ rating: k })}</td><td>${x}</td></tr>`))}
      <h2>Sakelar bahaya</h2>${table([["Bentuk"], ["Artinya"]], [["clear", "Aman."], ["tripped", "Menyala. Periksa laporannya sebelum membeli. Dua sakelar menyala menahan rating Menarik."], ["not_assessed", "Belum dinilai, jadi jangan dianggap aman."]].map(([k, x]) => `<tr><td>${sw(k)}</td><td>${x}</td></tr>`))}
      <p><strong>Arus kas</strong> menyala kalau kas dari operasi kurang dari ${num(c.forensic.cash_conversion_floor)}x laba, sekarang dan minimal satu periode lain. <strong>Tata kelola</strong> menyala kalau ada catatan serius, misalnya opini auditor buruk. <strong>Likuiditas</strong> menyala kalau nilai jual Anda lebih dari ${pct(c.market.participation_kill)} transaksi sehari.</p>
      <p>Sakelar yang menyala adalah tanda untuk membaca laporan, bukan bukti kecurangan.</p>
      <h2>Nilai yang mau dijual</h2><p>Geser di bagian atas sesuai nilai yang Anda pegang. Sakelar likuiditas dan rating ikut berubah. Saham yang mudah dijual senilai Rp10 juta bisa sulit dijual senilai Rp1 miliar.</p>
      <h2>Kisaran nilai</h2><p><strong>Pesimis</strong>, <strong>wajar</strong> dan <strong>optimis</strong> adalah hitungan kasar. Untuk perusahaan biasa, dasarnya laba usaha (EBITDA) dikali kelipatan emiten sejenis, dikurangi utang. Untuk bank, dasarnya modal dan ROE. Kalau dua cara itu tidak bisa dipakai, situs memakai P/B emiten sejenis dan menandainya "kasar".</p>
      <h2>Keyakinan data</h2>${table([["Tingkat"], ["Artinya"]], [["tinggi", "Lengkap, terbaru, dan angka utamanya cocok saat dicek silang."], ["sedang", "Terbaru, tetapi ada bagian yang kosong atau tidak bisa dicek silang."], ["rendah", "Kosong, terlalu lama, atau angkanya bertentangan."]].map(([k, x]) => `<tr><td>${trust(k)}</td><td>${x}</td></tr>`))}
      <h2>Istilah</h2><ul class="plain"><li><strong>12 bln s.d. Sep 2026</strong>: jumlah empat kuartal terakhir. Ini kondisi terkini, bukan satu tahun buku.</li><li><strong>P/E</strong>: harga dibanding laba setahun. <strong>P/B</strong>: harga dibanding modal bersih.</li><li><strong>ROE</strong>: laba dibanding modal. Makin tinggi makin efisien.</li><li><strong>NPL</strong>: kredit macet. <strong>CAR</strong>: kecukupan modal bank. <strong>LDR</strong>: kredit dibanding simpanan.</li><li><strong>VWAP</strong>: harga rata-rata yang dibayar pembeli sejak tanggal tertentu.</li></ul></article>`;
  }

  // ---------- routing
  function fail(e) {
    view.innerHTML = `<h1>Halaman ini gagal dimuat</h1><p style="margin-top:10px">${esc(e.message)}. Muat ulang halaman. Kalau tetap gagal, pembaruan data mungkin sedang berjalan, jadi coba lagi beberapa menit lagi.</p>`;
  }
  const OLD = { screener: "saring", sheet: "emiten", compare: "banding" }; // links shared before the Indonesian version
  let run = 0;
  async function route() {
    let [, name = "", arg = ""] = location.hash.replace(/^#/, "").split("/"); const id = ++run;
    name = OLD[name] || name || "saring";
    onTicket = addCompany = null; view.oninput = view.onchange = view.onclick = null;
    document.querySelectorAll("[data-nav]").forEach((a) => (a.dataset.nav === name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    try {
      if (name === "emiten" || name === "memo") {
        const want = decodeURIComponent(arg), t = U.rows.some((r) => r.ticker === want) ? want : state.last || (U.rows.some((r) => r.ticker === "BBRI") ? "BBRI" : U.rows[0].ticker);
        state.last = t; await (name === "emiten" ? emiten : memo)(t);
      } else if (name === "banding") await banding(arg);
      else if (name === "panduan") panduan();
      else saring();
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
    if (U.is_synthetic) b.push("Data uji sintetis. Perusahaan-perusahaan ini tidak ada.");
    else if (U.session && (new Date(U.generated_at) - new Date(U.session)) / 864e5 > 7) b.push(`Harga terakhir ${day(U.session, true)}. Yang lebih baru belum bisa diambil.`);
    if (U.failures.length) b.push(`Gagal diolah: ${U.failures.map((f) => f.ticker).join(", ")}.`);
    $("#banner").innerHTML = b.map((x) => `<div>${esc(x)}</div>`).join("");
    const made = new Date(U.generated_at).toLocaleString("id-ID", { timeZone: "Asia/Jakarta", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
    $("#foot").textContent = `${U.session ? `Harga sampai ${day(U.session, true)}. ` : ""}Diperbarui ${made} WIB. Dihitung otomatis dari aturan tetap. Bukan nasihat investasi.`;
    setupTicket();
    document.body.insertAdjacentHTML("beforeend", `<datalist id="all">${U.rows.map((r) => `<option value="${esc(r.ticker)}">${esc(r.name)}</option>`).join("")}</datalist>`);
    const pick = (e) => {
      const p = e.target.dataset && e.target.dataset.pick; if (!p) return;
      // Fires on Enter, and at once when a suggestion is tapped (its value is an exact ticker without a key press).
      const tapped = e.type === "input" && !(e instanceof InputEvent && e.inputType && e.inputType.startsWith("insertText")) && U.rows.some((r) => r.ticker === e.target.value);
      if (!tapped && e.type !== "change") return;
      const r = find(e.target.value); if (!r) { if (e.target.value) { e.target.setCustomValidity("Emiten tidak ditemukan"); e.target.reportValidity(); e.target.setCustomValidity(""); } return; }
      e.target.value = "";
      if (p === "add") addCompany && addCompany(r.ticker); else location.hash = `#/${p}/${encodeURIComponent(r.ticker)}`;
    };
    document.addEventListener("change", pick); document.addEventListener("input", pick);
    addEventListener("hashchange", route);
    route();
  }
  start();
})();
