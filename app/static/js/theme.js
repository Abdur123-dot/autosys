/*
 * Light / dark theme toggle, used on every page (public site and app).
 * The choice is remembered in localStorage; without a choice the page follows
 * the system setting, live. The starting theme is set earlier, in
 * templates/partials/theme_head.html, so the page never flashes.
 */
(function () {
  const root = document.documentElement;
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const text = window.autosysText || { toLight: "Switch to light theme", toDark: "Switch to dark theme" };
  const saved = () => { try { return localStorage.getItem("autosys-theme"); } catch (e) { return null; } };

  function apply(theme) {
    root.setAttribute("data-theme", theme);
    root.setAttribute("data-bs-theme", theme);           // Bootstrap components on app screens
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.setAttribute("aria-label", theme === "dark" ? text.toLight : text.toDark);
      button.setAttribute("aria-pressed", String(theme === "dark"));
    });
    // Charts read their colours from the tokens, so redraw them in the new theme.
    window.dispatchEvent(new CustomEvent("autosys:theme", { detail: theme }));
  }

  document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      try { localStorage.setItem("autosys-theme", next); } catch (e) { /* storage blocked */ }
      apply(next);
    });
  });
  system.addEventListener("change", (event) => { if (!saved()) apply(event.matches ? "dark" : "light"); });
  apply(root.getAttribute("data-theme") || (system.matches ? "dark" : "light"));
})();
