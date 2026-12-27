/* Ticket-dependent rules, mirrored from src/research/{microstructure,scoring}.py.
   All limits come from universe.json. tests/test_parity.py runs both versions side by side. */
(function (root) {
  "use strict";

  function interp(x, curve) {
    if (x <= curve[0][0]) return curve[0][1];
    for (let i = 1; i < curve.length; i++) {
      const [x0, y0] = curve[i - 1], [x1, y1] = curve[i];
      if (x <= x1) return y0 + ((y1 - y0) * (x - x0)) / (x1 - x0);
    }
    return curve[curve.length - 1][1];
  }

  function ticketImpact(ticket, m, cfg) {
    const none = { ticket, participation: null, participation_stressed: null, days: null, cost: null };
    if (!m || !m.adtv_20d) return none;
    const part = ticket / m.adtv_20d;
    return {
      ticket,
      participation: part,
      participation_stressed: m.adtv_stressed ? ticket / m.adtv_stressed : null,
      days: part / cfg.max_daily_participation,
      cost: m.sigma_daily == null ? null : m.tick_pct / 2 + cfg.impact_coefficient * m.sigma_daily * Math.sqrt(part),
    };
  }

  function liquiditySwitch(rec, impact, cfg) {
    const id = "KS_LIQUIDITY_TRAP", md = rec.market_data, limit = cfg.participation_kill;
    if (!md.ok) return { id, state: "not_assessed", reasons: [md.reason || "No traded value."] };
    if (impact.participation == null) return { id, state: "tripped", reasons: ["No shares traded in the last 20 days."] };
    const reasons = [], s = impact.participation_stressed;
    if (impact.participation > limit) reasons.push(`Ticket is ${Math.round(impact.participation * 100)}% of ADTV_20D (limit ${Math.round(limit * 100)}%).`);
    if (md.is_pump && (s == null || s > limit))
      reasons.push("Spike pattern: " + (s == null ? "nothing traded before the spike." : `ticket is ${s.toFixed(1)}x a normal day's trading before the spike.`));
    return { id, state: reasons.length ? "tripped" : "clear", reasons };
  }

  function rate(forensic, market, upside, tripped, cfg) {
    const blocked = tripped >= cfg.block_at_kill_switches;
    if (forensic == null || market == null) return { rating: "NOT RATED", composite: null, overweight_blocked: blocked, capped: false };
    const composite = cfg.forensic_weight * forensic + cfg.market_weight * market;
    let rating = "NEUTRAL";
    if (composite < cfg.underweight_score || (upside != null && upside <= cfg.underweight_downside)) rating = "UNDERWEIGHT";
    else if (composite >= cfg.overweight_score && upside != null && upside >= cfg.overweight_upside) rating = "OVERWEIGHT";
    const capped = blocked && rating === "OVERWEIGHT";
    return { rating: capped ? "NEUTRAL" : rating, composite, overweight_blocked: blocked, capped };
  }

  function evaluateTicket(rec, ticket, config) {
    const cfg = config.market, md = rec.market_data;
    const impact = ticketImpact(ticket, md.ok ? md.metrics : null, cfg);
    const liquidity = liquiditySwitch(rec, impact, cfg);
    let score = null;
    if (md.ok && impact.participation != null) {
      const w = cfg.weights.ticket, s = md.static;
      score = Math.min(s.cap, (100 * (s.points + w * interp(impact.participation, cfg.ticket_curve))) / (s.weight + w));
    }
    const switches = [...rec.kill_switches_fixed, liquidity];
    const tripped = switches.filter((k) => k.state === "tripped").length;
    const upside = rec.valuation.scenarios ? rec.valuation.scenarios.base.upside : null;
    return {
      ...impact, market_score: score, liquidity, switches, tripped,
      slippage_warning: impact.participation != null && impact.participation > cfg.participation_warn,
      ...rate(rec.forensic.score, score, upside, tripped, config.rating),
    };
  }

  const api = { interp, ticketImpact, evaluateTicket, rate };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Model = api;
})(this);
