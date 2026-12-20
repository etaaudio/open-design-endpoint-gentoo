// Runs before the page is drawn: the theme this Pi uses, as this browser last saw it,
// so the page doesn't flash the default (Wireframe, set on <html>). app.js then reads the Pi's own choice.
(function () {
  try {
    var t = localStorage.getItem("ode-theme");
    if (t) document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* storage blocked: the default theme until app.js loads */ }
})();
