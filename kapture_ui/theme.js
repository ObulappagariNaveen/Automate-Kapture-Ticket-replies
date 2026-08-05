/*
 * Loaded synchronously in <head> so the saved theme is applied before first
 * paint. Without this the page flashes the default theme on every load.
 */
(function () {
  try {
    const saved = localStorage.getItem("kaptureTheme");
    if (saved === "light" || saved === "dark") {
      document.documentElement.setAttribute("data-theme", saved);
    }
  } catch (err) {
    /* localStorage can be blocked; the OS preference still applies. */
  }
})();
