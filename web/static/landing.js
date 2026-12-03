// Landing page: the demo video loads only when someone presses play (the page ships a poster frame, no video bytes).
(() => {
"use strict";
const fig = document.getElementById("lp-demo"), btn = document.getElementById("lp-play"), img = document.getElementById("lp-poster");
if (!fig || !btn) return;
btn.addEventListener("click", () => {
  const v = document.createElement("video");
  v.src = "/static/assets/demo/demo-backtester.mp4";
  v.poster = img.src; v.controls = true; v.playsInline = true; v.preload = "auto"; v.setAttribute("aria-label", "Chronos Edge demo video");
  img.replaceWith(v); fig.classList.add("playing");
  v.play().catch(() => {});
});
})();
