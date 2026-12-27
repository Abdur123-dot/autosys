/*
 * Shared Chart.js setup for the app (dashboard and forecast pages).
 *
 * Colours are read from the design tokens (tokens.css), so charts use the same
 * red / blue / black / white palette as everything else, pass the same
 * contrast checks, and switch with the light / dark theme. Pages register a
 * draw function with AutoSysCharts.draw(); it runs once Chart.js is loaded and
 * again whenever the theme changes (theme.js sends "autosys:theme").
 *
 * Fills: bars and areas use a gradient from the bright to the deep shade of
 * the same colour (never red into blue), built for each chart's own area so
 * it lines up with the bars whatever their size. Horizontal bar charts get a
 * left-to-right gradient, vertical ones top-to-bottom.
 *
 * Motion: charts grow in once on a decelerating curve (easeOutQuart is
 * Chart.js's closest match to the base curve); no motion for visitors who ask
 * for reduced motion.
 */
window.AutoSysCharts = (function () {
  const drawers = [];
  const charts = [];
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /** A design token's current value, e.g. token("--chart-1"). */
  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  /** "#RRGGBB" plus an alpha (0 to 1) as an rgba() string. */
  function alpha(hex, a) {
    const n = parseInt(hex.replace("#", ""), 16);
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
  }

  /**
   * A scriptable Chart.js colour: a gradient from `from` to `to` across the
   * chart area (vertical bars and lines: top to bottom; horizontal bars:
   * left to right, so the bright end is at the tip of the bar).
   */
  function gradient(from, to) {
    return (context) => {
      const chart = context.chart;
      const area = chart.chartArea;
      if (!area) return from; // first layout pass, before the area is known
      const horizontal = chart.options.indexAxis === "y";
      const g = horizontal
        ? chart.ctx.createLinearGradient(area.left, 0, area.right, 0)
        : chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
      g.addColorStop(0, horizontal ? to : from);
      g.addColorStop(1, horizontal ? from : to);
      return g;
    };
  }

  /** The palette for the current theme. */
  function colors() {
    const blue = token("--chart-1"), red = token("--chart-2");
    const blueDeep = token("--chart-1-deep"), redDeep = token("--chart-2-deep");
    return {
      blueFill: gradient(blue, blueDeep), redFill: gradient(red, redDeep),
      blueArea: gradient(alpha(blue, 0.32), alpha(blue, 0)),
      alpha,
      blue, red, grey: token("--chart-3"),
      band: token("--chart-band"), grid: token("--chart-grid"), text: token("--chart-text"),
      surface: token("--surface-primary"), ink: token("--text-primary"),
      ok: token("--status-ok-fg"), low: token("--status-low-fg"), out: token("--status-out-bg"),
    };
  }

  /** Apply shared defaults (font, colours, animation) for the current theme. */
  function applyDefaults() {
    const c = colors();
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.font.size = 12;
    Chart.defaults.color = c.text;
    Chart.defaults.borderColor = c.grid;
    Chart.defaults.animation = reduced ? false : { duration: 900, easing: "easeOutQuart" };
    // Colours are not animated: Chart.js cannot blend one gradient into another
    // (it throws "this._fn is not a function"). Bars still grow in.
    Chart.defaults.animations.colors = false;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.tooltip.backgroundColor = c.ink;
    Chart.defaults.plugins.tooltip.titleColor = c.surface;
    Chart.defaults.plugins.tooltip.bodyColor = c.surface;
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 8;
  }

  function redraw() {
    if (!window.Chart) return;
    applyDefaults();
    while (charts.length) charts.pop().destroy();
    drawers.forEach((draw) => draw(colors()).forEach((chart) => chart && charts.push(chart)));
  }

  /**
   * Register a page's charts. `draw(colors)` must create its charts and
   * return them in an array, so they can be redrawn when the theme changes.
   */
  function draw(fn) {
    drawers.push(fn);
    if (window.Chart) redraw();
  }

  window.addEventListener("autosys:theme", () => redraw());
  return { draw, redraw, colors, token, gradient, alpha };
})();
