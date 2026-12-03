#!/usr/bin/env node
/* QA for the design overhaul: landing page (signed out), hidden nav when signed out, desktop sidebar and phone bottom bar
   when signed in, no horizontal overflow, 44px touch targets on phones, sidebar fits the viewport, routes still load.
   Usage: NODE_PATH=... node tests/design_overhaul_qa.cjs <base_url> [screenshot_dir] */
const { chromium } = require("playwright");
const assert = require("assert");
const path = require("path");
const fs = require("fs");
const base = (process.argv[2] || "http://127.0.0.1:8094").replace(/\/$/, "");
const shots = process.argv[3];
if (shots) fs.mkdirSync(shots, { recursive: true });
const EMAIL = `qa-${Date.now()}@example.com`, PW = "design qa password long";
const bad = [];
const ok = m => console.log("ok ", m);
const D = { width: 1440, height: 900 }, M = { width: 390, height: 844 };

async function overflow(page, where) {
  const o = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, w: window.innerWidth }));
  if (o.sw > o.w) bad.push(`${where}: horizontal overflow ${o.sw} > ${o.w}`);
}
async function taps(page, where) {
  const small = await page.evaluate(() => [...document.querySelectorAll("a.btn,button,.nav a,.nav button,.acct-btn,input,select")].filter(e => {
    const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && e.type !== "checkbox" && e.type !== "radio" && e.type !== "file" && e.type !== "range" && (r.height < 43.5 || r.width < 43.5);
  }).map(e => (e.id || e.className || e.tagName) + ":" + Math.round(e.getBoundingClientRect().width) + "x" + Math.round(e.getBoundingClientRect().height)).slice(0, 8));
  if (small.length) bad.push(`${where}: small tap targets ${small.join(", ")}`);
}
const snap = (page, name, full) => shots ? page.screenshot({ path: path.join(shots, name + ".png"), fullPage: !!full }) : null;
const visible = (page, sel) => page.isVisible(sel);

(async () => {
  const browser = await chromium.launch({ channel: "chrome", args: ["--no-sandbox", "--disable-gpu"] });
  try {
    // ---- signed out
    for (const [label, vp, mob] of [["desktop", D, false], ["mobile", M, true]]) {
      const ctx = await browser.newContext({ viewport: vp, isMobile: mob, hasTouch: mob });
      const p = await ctx.newPage();
      await p.goto(base + "/", { waitUntil: "networkidle" });
      assert(await visible(p, "#lp-h"), "landing hero visible at /");
      assert((await p.textContent(".wordmark")).trim() === "Chronos Edge", "wordmark");
      assert(await p.locator(".lp-demo").count() === 1, "demo present");
      assert(!(await p.content()).includes("<video"), "video not loaded until play");
      const txt = (await p.textContent("body")).toLowerCase();
      for (const w of ["chronosbacktest", "copy trading", "live scan", "drop a screenshot"]) assert(!txt.includes(w), "landing must not mention " + w);
      assert(!(await visible(p, "#nav")), "no app nav on landing");
      await overflow(p, `landing ${label}`); if (mob) await taps(p, `landing ${label}`);
      await snap(p, `landing-${label}`, true);
      await p.click("#lp-play");
      await p.waitForSelector("#lp-demo video");
      ok(`landing ${label}: hero, demo poster, play loads the video`);
      for (const route of ["/backtest", "/replay", "/journal", "/calculator", "/copy-trading", "/signin", "/signup", "/?view=library"]) {
        const r = await p.goto(base + route, { waitUntil: "networkidle" });
        assert(r.status() === 200, route + " " + r.status());
        if (!route.startsWith("/sign")) assert(!(await visible(p, "#nav")), `app nav hidden signed out on ${route}`);
        await overflow(p, `${route} signed out ${label}`);
      }
      await p.goto(base + "/backtest", { waitUntil: "networkidle" });
      assert(await visible(p, "#acct-signin"), "sign in link on backtester");
      await snap(p, `backtest-signed-out-${label}`);
      ok(`${label}: routes load, nav hidden signed out`);
      await ctx.close();
    }
    // ---- signed in
    for (const [label, vp, mob] of [["desktop", D, false], ["mobile", M, true]]) {
      const ctx = await browser.newContext({ viewport: vp, isMobile: mob, hasTouch: mob });
      const p = await ctx.newPage();
      await p.goto(base + "/signup", { waitUntil: "networkidle" });
      await p.fill("#email", EMAIL); await p.fill("#password", PW);
      await p.click("#auth-submit").catch(() => {});
      await p.waitForURL(u => !/\/signup/.test(u.pathname), { timeout: 20000 }).catch(async () => {
        await p.goto(base + "/signin", { waitUntil: "networkidle" }); await p.fill("#email", EMAIL); await p.fill("#password", PW); await p.click("#auth-submit");
        await p.waitForURL(u => !/\/signin/.test(u.pathname));
      });
      for (const route of ["/", "/backtest", "/replay", "/journal", "/calculator", "/copy-trading"]) {
        await p.goto(base + route, { waitUntil: "networkidle" });
        await p.waitForSelector("#acct-menu-btn:not([hidden])");
        if (route === "/") assert(await visible(p, "#view-bt, #f"), "signed in / is the backtester");
        assert(await visible(p, "#nav"), `nav visible signed in on ${route}`);
        await overflow(p, `${route} signed in ${label}`);
        if (!mob) {
          const g = await p.evaluate(() => { const t = document.getElementById("topbar").getBoundingClientRect(); const n = document.getElementById("nav").getBoundingClientRect();
            const items = [...document.querySelectorAll("#nav a.tab,#nav button")].filter(e => e.offsetParent).map(e => e.textContent.trim());
            return { left: t.left, w: t.width, h: t.height, vh: innerHeight, items, copy: !!document.querySelector("#tab-ct") && getComputedStyle(document.getElementById("tab-ct")).display !== "none" }; });
          assert(g.left === 0 && g.w > 200 && Math.abs(g.h - g.vh) < 2, `sidebar geometry on ${route}: ${JSON.stringify(g)}`);
          assert(g.copy, "Copy trading is in the signed-in nav");
        } else await taps(p, `${route} signed in mobile nav`);
        if (["/", "/replay", "/journal", "/calculator"].includes(route)) await snap(p, `${route === "/" ? "app" : route.slice(1)}-${label}`);
      }
      await p.goto(base + "/", { waitUntil: "networkidle" });
      await p.click("#acct-menu-btn"); await p.waitForSelector("#acct-menu:not([hidden])"); await p.waitForTimeout(400);
      const vis = await p.evaluate(() => { const r = document.getElementById("acct-menu").getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth; });
      assert(vis, `account menu inside the viewport (${label})`);
      await snap(p, `account-menu-${label}`);
      ok(`${label}: signed-in shell (${mob ? "bottom bar" : "sidebar"}) ok`);
      if (label === "mobile") {
        const csrf = await p.evaluate(async () => (await (await fetch("/api/auth/me", { credentials: "same-origin" })).json()).csrf);
        const r = await p.evaluate(async (a) => { const x = await fetch("/api/auth/delete", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRF-Token": a.csrf }, body: JSON.stringify({ password: a.pw }) }); return x.status; }, { csrf, pw: PW });
        ok("cleanup: qa account deleted (" + r + ")");
      }
      await ctx.close();
    }
  } finally { await browser.close(); }
  if (bad.length) { console.log("PROBLEMS:\n" + bad.join("\n")); process.exit(1); }
  console.log("ALL_OK");
})().catch(e => { console.error("FAIL", e.message); process.exit(1); });
