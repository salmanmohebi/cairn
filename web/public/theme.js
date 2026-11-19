// Set the theme before the first paint (no flash). Storage can fail; ignore it.
// This is a file (not an inline script) so the Content-Security-Policy needs no hash.
(function () {
  var t = "system";
  try {
    t = localStorage.getItem("cairn-theme") || "system";
  } catch (e) {}
  var dark = t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  if (dark) document.documentElement.classList.add("dark");
})();
