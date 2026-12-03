(function () {
  "use strict";
  var body = document.getElementById("ad-body");
  var days = 30;
  function el(t, c, h) { var e = document.createElement(t); if (c) e.className = c; if (h != null) e.textContent = h; return e; }
  function fmt(n) { return n == null ? "n/a" : String(n); }
  function pct(v) { return v == null ? "n/a" : v + "%"; }
  function card(title, sub) { var c = el("div", "ad-card"); c.appendChild(el("h2", null, title)); if (sub) c.appendChild(el("p", "sub", sub)); return c; }
  function stat(label, n, accent, small) {
    var c = el("div", "ad-card"); c.appendChild(el("div", "ad-k", label));
    var v = el("div", "ad-n" + (accent ? " accent" : ""), fmt(n));
    if (small) v.appendChild(el("small", null, small));
    c.appendChild(v); return c;
  }
  var NS = "http://www.w3.org/2000/svg";
  function chart(series, kind) {
    var W = 600, H = 150, pl = 28, pb = 18, pt = 8;
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("class", "ad-chart"); svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("role", "img");
    var max = Math.max.apply(null, series.map(function (p) { return p.count; }).concat([1]));
    function add(tag, attrs, txt) { var e = document.createElementNS(NS, tag); for (var k in attrs) e.setAttribute(k, attrs[k]); if (txt != null) e.textContent = txt; svg.appendChild(e); return e; }
    add("line", { x1: pl, x2: W, y1: H - pb, y2: H - pb, "class": "grid" });
    add("text", { x: 0, y: pt + 8, "class": "ax" }, String(max));
    add("text", { x: 0, y: H - pb, "class": "ax" }, "0");
    var n = series.length, bw = (W - pl) / n;
    if (kind === "line") {
      var pts = series.map(function (p, i) { return (pl + bw * (i + .5)).toFixed(1) + "," + (H - pb - (H - pb - pt) * p.count / max).toFixed(1); });
      add("polyline", { points: pts.join(" "), "class": "line" });
    } else {
      series.forEach(function (p, i) {
        var h = (H - pb - pt) * p.count / max;
        var r = add("rect", { x: (pl + bw * i + 1).toFixed(1), y: (H - pb - h).toFixed(1), width: Math.max(bw - 2, 1).toFixed(1), height: Math.max(h, p.count ? 1 : 0).toFixed(1), rx: 2, "class": "bar" });
        r.appendChild(Object.assign(document.createElementNS(NS, "title"), { textContent: p.date + ": " + p.count }));
      });
    }
    add("text", { x: pl, y: H - 3, "class": "ax" }, series[0].date.slice(5));
    var last = add("text", { x: W, y: H - 3, "class": "ax", "text-anchor": "end" }, series[n - 1].date.slice(5));
    svg.setAttribute("aria-label", "Chart " + series[0].date + " to " + series[n - 1].date);
    return svg;
  }
  function table(head, rows) {
    var t = el("table", "ad-tbl"), th = el("thead"), tr = el("tr");
    head.forEach(function (h, i) { var c = el("th", i ? "num" : null, h); tr.appendChild(c); });
    th.appendChild(tr); t.appendChild(th);
    var tb = el("tbody");
    rows.forEach(function (r) { var x = el("tr"); r.forEach(function (v, i) { x.appendChild(el("td", i ? "num" : null, v)); }); tb.appendChild(x); });
    t.appendChild(tb); var w = el("div", "ad-scroll"); w.appendChild(t); return w;
  }
  function render(s) {
    body.textContent = "";
    var g = el("div", "ad-grid");
    g.appendChild(stat("Total accounts", s.totals.users, true));
    g.appendChild(stat("Sign-ups, last 7 days", s.signups.windows.last_7_days));
    g.appendChild(stat("Active today", s.active.dau_today));
    g.appendChild(stat("Active, 7 days", s.active.wau));
    g.appendChild(stat("Active, 30 days", s.active.mau));
    body.appendChild(g);

    var two = el("div", "ad-two");
    var c1 = card("Sign-ups per day", "Last " + s.range_days + " days, from account creation dates (real data)");
    c1.appendChild(chart(s.signups.daily, "bar")); two.appendChild(c1);
    var c2 = card("Total accounts over time", "Cumulative");
    c2.appendChild(chart(s.signups.daily.map(function (p) { return { date: p.date, count: p.total }; }), "line")); two.appendChild(c2);
    var c3 = card("Daily active users", "Users who did something that day");
    c3.appendChild(chart(s.active.daily, "bar")); two.appendChild(c3);
    var c4 = card("Weekly active users (rolling 7 days)", "Distinct users in the 7 days ending that day");
    c4.appendChild(chart(s.active.weekly_rolling, "line")); two.appendChild(c4);
    body.appendChild(two);

    var f = s.features, t = f.totals, bt = f.backtests_tracked;
    var fc = card("Feature usage", "All time");
    fc.appendChild(table(["Feature", "Total", "Users"], [
      ["Backtests run (new tracking)", fmt(bt.total), "n/a"],
      ["Saved backtest runs", fmt(t.saved_backtest_runs), fmt(f.users_who_used.saved_backtest_runs)],
      ["Saved strategies", fmt(t.saved_strategies), fmt(f.users_who_used.saved_strategies)],
      ["Replay sessions", fmt(t.replay_sessions) + " (" + f.replay_finished + " finished)", fmt(f.users_who_used.replays)],
      ["Replay trades", fmt(t.replay_trades), "n/a"],
      ["Journal trades", fmt(t.journal_trades) + " (" + f.journal_closed_trades + " closed)", fmt(f.users_who_used.journal_trades)]
    ]));
    var modes = Object.keys(f.replay_by_mode);
    if (modes.length) fc.appendChild(el("p", "sub", "Replay by mode: " + modes.map(function (m) { return m + " " + f.replay_by_mode[m]; }).join(", ")));
    var bn = el("p", "sub", bt.tracking_since ? "Backtest counting started " + bt.tracking_since.slice(0, 10) + ". " + bt.last_30_days + " in the last 30 days, " + bt.signed_out + " from signed-out visitors." : "Backtest counting has not recorded anything yet; it fills as people run tests.");
    fc.appendChild(bn);
    var rc = card("Retention", "Share of sign-ups active again on a later day");
    var r = s.retention;
    rc.appendChild(table(["Window after sign-up", "Returned", "Of"], [
      ["Days 1-7", pct(r.day_1_to_7.percent), fmt(r.day_1_to_7.eligible_users)],
      ["Days 8-30", pct(r.day_8_to_30.percent), fmt(r.day_8_to_30.eligible_users)]
    ]));
    var two2 = el("div", "ad-two"); two2.appendChild(fc); two2.appendChild(rc); body.appendChild(two2);

    var cc = card("Weekly cohorts", "Rows are sign-up weeks. Cells fill in only after that week has fully passed.");
    if (!s.cohorts.length) cc.appendChild(el("p", "ad-empty", "No accounts yet."));
    else cc.appendChild(table(["Week of", "Users", "Wk 0 (d1-6)", "Wk 1", "Wk 2", "Wk 3", "Wk 4"],
      s.cohorts.map(function (c) { return [c.week_of, String(c.users)].concat(c.weeks.map(function (w) { return w ? pct(w.percent) : "·"; })); })));
    body.appendChild(cc);

    var nc = card("How to read this");
    var ul = el("ul", "ad-notes");
    [s.notes.active_definition, s.notes.retention_definition].concat(s.notes.limits).forEach(function (x) { ul.appendChild(el("li", null, x)); });
    nc.appendChild(ul); nc.style.marginTop = "18px"; body.appendChild(nc);
  }
  function load() {
    fetch("/api/admin/stats?days=" + days, { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("x"); return r.json(); })
      .then(render)
      .catch(function () { body.textContent = ""; body.appendChild(el("p", "muted", "Not available.")); });
  }
  document.querySelectorAll(".ad-range .pill").forEach(function (b) {
    b.addEventListener("click", function () {
      days = +b.dataset.days;
      document.querySelectorAll(".ad-range .pill").forEach(function (x) { x.classList.toggle("on", x === b); });
      load();
    });
  });
  load();
})();
