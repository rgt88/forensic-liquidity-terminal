/* Small SVG charts, no library. Each function draws into `el` and redraws when its width changes. */
(function () {
  "use strict";
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function responsive(el, draw) {
    let last = 0;
    const go = () => { const w = Math.floor(el.clientWidth); if (w > 0 && w !== last) { last = w; draw(w); } };
    new ResizeObserver(go).observe(el);
    go();
  }

  function ticks(lo, hi, n) {
    const raw = (hi - lo) / n || 1, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw);
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
    return out;
  }

  const LINES = [["close", "Harga", "--ink"], ["ema20", "EMA 20", "--s1"], ["ema50", "EMA 50", "--s2"], ["ema200", "EMA 200", "--s3"], ["avwap", "VWAP", "--s4"]];

  function price(el, chart, opt) {
    const n = Math.min(opt.days, chart.date.length), cut = (a) => a.slice(-n);
    const date = cut(chart.date), high = cut(chart.high), low = cut(chart.low), vol = cut(chart.volume);
    const s = { close: cut(chart.close), ema20: cut(chart.ema20), ema50: cut(chart.ema50), ema200: cut(chart.ema200), avwap: cut(chart.avwap[opt.anchor].line) };
    const vp = chart.profile;
    responsive(el, (W) => {
      const L = 6, axis = 52, prof = Math.round(Math.min(130, W * 0.18)), H = W < 560 ? 300 : 380, volH = 54, T = 10;
      const pw = W - L - axis - prof - 8, ph = H - volH - 44;
      const all = Object.values(s).flat().filter((v) => v != null).concat(high, low);
      let lo = Math.min(...all), hi = Math.max(...all);
      const pad = (hi - lo) * 0.04 || 1; lo = Math.max(0, lo - pad); hi += pad;
      const x = (i) => L + (n === 1 ? pw / 2 : (i / (n - 1)) * pw), y = (v) => T + ph - ((v - lo) / (hi - lo)) * ph;
      const path = (a) => { let d = "", pen = false; a.forEach((v, i) => { if (v == null) { pen = false; return; } d += (pen ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1); pen = true; }); return d; };
      let g = "";
      for (const v of ticks(lo, hi, 5)) g += `<line class="grid" x1="${L}" x2="${L + pw}" y1="${y(v)}" y2="${y(v)}"/><text class="tick" x="${W - 2}" y="${y(v) + 4}" text-anchor="end">${opt.fmt(v)}</text>`;
      // volume at price, sharing the price axis
      const px = L + pw + 8, vmax = Math.max(...vp.volume) || 1;
      if (vp.step) vp.volume.forEach((v, i) => {
        const a = vp.low + vp.step * i, b = a + vp.step; if (b < lo || a > hi) return;
        const inside = a >= vp.val - 1e-9 && b <= vp.vah + 1e-9;
        const top = y(Math.min(b, hi)), h = Math.max(1, y(Math.max(a, lo)) - top - 1);
        g += `<rect x="${px}" y="${top}" width="${Math.max(1, (v / vmax) * (prof - 6))}" height="${h}" class="${inside ? "vp-in" : "vp-out"}"/>`;
      });
      if (vp.poc >= lo && vp.poc <= hi) g += `<line class="ref" x1="${L}" x2="${px + prof - 6}" y1="${y(vp.poc)}" y2="${y(vp.poc)}"/>`;
      const vT = T + ph + 16, vm = Math.max(...vol) || 1, bw = Math.max(1, pw / n - 1);
      vol.forEach((v, i) => { const h = (v / vm) * volH; g += `<rect class="vol" x="${x(i) - bw / 2}" y="${vT + volH - h}" width="${bw}" height="${h}"/>`; });
      LINES.slice().reverse().forEach(([k, , c]) => { g += `<path d="${path(s[k])}" fill="none" stroke="var(${c})" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`; });
      if (vp.poc >= lo && vp.poc <= hi) g += `<text class="tick strong halo" x="${L + 2}" y="${y(vp.poc) - 5}">Paling banyak transaksi ${opt.fmt(vp.poc)}</text>`;
      const m = Math.max(2, Math.floor(pw / 90));
      for (let i = 0; i <= m; i++) { const k = Math.round((i / m) * (n - 1)); g += `<text class="tick" x="${x(k)}" y="${H - 6}" text-anchor="${i === 0 ? "start" : i === m ? "end" : "middle"}">${opt.day(date[k])}</text>`; }
      el.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" tabindex="0" role="img" aria-label="${esc(opt.label)}">${g}<line class="cross" y1="${T}" y2="${vT + volH}" visibility="hidden"/></svg><div class="tip" hidden></div>`;
      const svg = el.firstChild, cross = svg.querySelector(".cross"), tip = el.lastChild;
      let cur = n - 1;
      const show = (i) => {
        cur = Math.max(0, Math.min(n - 1, i));
        cross.setAttribute("x1", x(cur)); cross.setAttribute("x2", x(cur)); cross.setAttribute("visibility", "visible");
        tip.hidden = false;
        tip.innerHTML = `<b>${opt.day(date[cur], true)}</b>` + LINES.map(([k, name, c]) => (s[k][cur] == null ? "" : `<div><i style="background:var(${c})"></i>${name}<span>${opt.fmt(s[k][cur])}</span></div>`)).join("") + `<div><i class="vol"></i>Volume<span>${opt.compact(vol[cur])}</span></div>`;
        const left = x(cur) + 12 + tip.offsetWidth > W ? x(cur) - 12 - tip.offsetWidth : x(cur) + 12;
        tip.style.left = Math.max(0, left) + "px";
      };
      const hide = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); };
      svg.onpointermove = svg.onpointerdown = (e) => show(Math.round(((e.clientX - svg.getBoundingClientRect().left - L) / pw) * (n - 1)));
      svg.onpointerleave = hide; svg.onblur = hide;
      svg.onkeydown = (e) => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); show(cur + d); } };
    });
  }

  /* Grouped columns. series: [{name, color, values}], all on one axis. */
  function columns(el, labels, series, opt) {
    responsive(el, (W) => {
      const H = 230, L = 58, T = 22, B = 26, pw = W - L - (series.length > 1 ? 30 : 4), ph = H - T - B;
      const vals = series.flatMap((s) => s.values).filter((v) => v != null).concat(0, opt.refs ? opt.refs.map((r) => r[0]) : []);
      let lo = Math.min(...vals), hi = Math.max(...vals);
      if (hi === lo) hi = lo + 1;
      hi += (hi - lo) * 0.06; if (lo < 0) lo -= (hi - lo) * 0.06;
      const y = (v) => T + ph - ((v - lo) / (hi - lo)) * ph, band = pw / labels.length;
      const bw = Math.min(24, (band * 0.7 - 2 * (series.length - 1)) / series.length);
      let g = "";
      for (const v of ticks(lo, hi, 4)) g += `<line class="${v === 0 ? "zero" : "grid"}" x1="${L}" x2="${W - 4}" y1="${y(v)}" y2="${y(v)}"/><text class="tick" x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${opt.fmt(v)}</text>`;
      labels.forEach((lab, i) => {
        const cx = L + band * (i + 0.5), full = bw * series.length + 2 * (series.length - 1);
        series.forEach((s, j) => {
          const v = s.values[i], x0 = cx - full / 2 + j * (bw + 2);
          if (v == null) { g += `<text class="tick" x="${x0 + bw / 2}" y="${y(0) - 5}" text-anchor="middle">–</text>`; return; }
          const y0 = y(0), y1 = y(v), r = Math.min(4, Math.abs(y1 - y0)), k = v >= 0 ? 1 : -1;
          g += `<path fill="var(${s.color})" d="M${x0} ${y0}V${y1 + k * r}Q${x0} ${y1} ${x0 + r} ${y1}H${x0 + bw - r}Q${x0 + bw} ${y1} ${x0 + bw} ${y1 + k * r}V${y0}Z"/>`;
          if (i === labels.length - 1) g += `<text class="tick strong halo" x="${series.length === 1 ? x0 + bw / 2 : j ? x0 : x0 + bw}" y="${v >= 0 ? y1 - 5 : y1 + 13}" text-anchor="${series.length === 1 ? "middle" : j ? "start" : "end"}">${opt.fmt(v)}</text>`;
        });
        g += `<text class="tick" x="${cx}" y="${H - 6}" text-anchor="middle">${esc(lab)}</text><rect class="hit" data-i="${i}" x="${L + band * i}" y="${T}" width="${band}" height="${ph}"/>`;
      });
      for (const [v, name] of opt.refs || []) g += `<line class="ref" x1="${L}" x2="${W - 4}" y1="${y(v)}" y2="${y(v)}"/><text class="tick strong halo" x="${L + 4}" y="${y(v) - 5}">${esc(name)}</text>`;
      el.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(opt.label)}">${g}</svg><div class="tip" hidden></div>`;
      const tip = el.lastChild;
      el.querySelectorAll(".hit").forEach((r) => {
        r.onpointerenter = r.onpointerdown = () => {
          const i = +r.dataset.i; tip.hidden = false;
          tip.innerHTML = `<b>${esc(labels[i])}</b>` + series.map((s) => `<div><i style="background:var(${s.color})"></i>${esc(s.name)}<span>${s.values[i] == null ? "–" : opt.fmt(s.values[i])}</span></div>`).join("");
          const cx = L + band * (i + 0.5);
          tip.style.left = Math.max(0, Math.min(W - tip.offsetWidth, cx - tip.offsetWidth / 2)) + "px";
        };
        r.onpointerleave = () => { tip.hidden = true; };
      });
    });
  }

  /* Bear / base / bull against today's price, on one line. */
  function range(el, v, price, fmt, names) {
    responsive(el, (W) => {
      const pts = ["bear", "base", "bull"].map((k) => [names[k], v[k].value]);
      const lo = Math.min(price, v.bear.value) * 0.94, hi = Math.max(price, v.bull.value) * 1.04, P = 34;
      const x = (n) => P + ((n - lo) / (hi - lo)) * (W - 2 * P), Y = 56;
      let g = `<line class="rail" x1="${x(lo)}" x2="${x(hi)}" y1="${Y}" y2="${Y}"/><line class="span" x1="${x(v.bear.value)}" x2="${x(v.bull.value)}" y1="${Y}" y2="${Y}"/>`;
      const tight = pts.some(([, val], i) => i && x(val) - x(pts[i - 1][1]) < 62);
      if (tight) { const mid = x(v.base.value), a = mid < W / 3 ? "start" : mid > (W * 2) / 3 ? "end" : "middle"; g += `<text class="tick strong" x="${a === "start" ? 4 : a === "end" ? W - 4 : mid}" y="${Y + 28}" text-anchor="${a}">${pts.map(([n, val]) => `${n} ${fmt(val)}`).join(", ")}</text>`; }
      pts.forEach(([n, val]) => {
        const cx = x(val);
        g += `<circle class="dot" cx="${cx}" cy="${Y}" r="6"/>` + (tight ? "" : `<text class="tick strong" x="${cx}" y="${Y + 24}" text-anchor="middle">${fmt(val)}</text><text class="tick" x="${cx}" y="${Y + 40}" text-anchor="middle">${n}</text>`);
      });
      const cx = x(price), a = cx < 70 ? "start" : cx > W - 70 ? "end" : "middle";
      g += `<path class="now" d="M${cx} ${Y - 9}l-6 -10h12z"/><text class="tick strong" x="${cx}" y="${Y - 26}" text-anchor="${a}">Harga ${fmt(price)}</text>`;
      el.innerHTML = `<svg width="${W}" height="100" role="img" aria-label="${pts.map(([n, x]) => `${n} ${fmt(x)}`).join(", ")}, harga ${fmt(price)}">${g}</svg>`;
    });
  }

  window.Charts = { price, columns, range, LINES, esc };
})();
