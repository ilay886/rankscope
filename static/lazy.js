/* Loads the big libraries (charts, maps, QR codes) only when a page needs them, so the first screen opens faster.
   Must be the first script: the pages call `new Chart(...)` and `rsLib("leaflet")`. */
(() => {
  // index.html names each library in a <meta name="rs-lib-…"> tag; the server adds the file's version to it
  const addr = (name, fallback) => (document.querySelector(`meta[name="rs-lib-${name}"]`) || {}).content || fallback;
  const LIBS = {
    chart: { js: addr("chart", "/static/chart.umd.min.js") },
    leaflet: { js: addr("leaflet", "/static/vendor/leaflet.js"), css: addr("leaflet-css", "/static/vendor/leaflet.css") },
    qrcode: { js: addr("qrcode", "/static/vendor/qrcode.js") },
  };
  const loading = {};

  // rsLib("leaflet") -> a promise that is done when the library is ready (asks the server only once)
  window.rsLib = (name) => {
    const lib = LIBS[name];
    if (!lib) return Promise.reject(new Error("Unknown library: " + name));
    if (!loading[name]) {
      loading[name] = new Promise((done, fail) => {
        if (lib.css) {
          const l = document.createElement("link");
          l.rel = "stylesheet"; l.href = lib.css;
          document.head.appendChild(l);
        }
        const s = document.createElement("script");
        s.src = lib.js;
        s.onload = () => done();
        s.onerror = () => { delete loading[name]; s.remove(); fail(new Error("Could not load " + name)); };
        document.head.appendChild(s);
      });
    }
    return loading[name];
  };

  // Stand-in for Chart.js until the real one arrives. Pages keep writing `charts.push(new Chart(canvas, config))`;
  // the chart is drawn as soon as the library has loaded (unless the page was left in the meantime).
  let Real = null;
  const waiting = new Set();
  class LazyChart {
    constructor(canvas, config) {
      this.canvas = canvas; this.config = config; this.real = null; this.dead = false;
      waiting.add(this);
      window.rsLib("chart").then(flush).catch(() => {});
    }
    draw() {
      if (this.dead || this.real || !this.canvas || !this.canvas.isConnected) return;
      try { this.real = new Real(this.canvas, this.config); } catch (e) { console.error(e); }
    }
    destroy() { this.dead = true; waiting.delete(this); if (this.real) this.real.destroy(); }
    update(...a) { if (this.real) this.real.update(...a); }
    resize(...a) { if (this.real) this.real.resize(...a); }
    get data() { return this.real ? this.real.data : this.config.data; }
    get options() { return this.real ? this.real.options : this.config.options; }
  }
  function flush() {
    if (!Real && window.Chart && window.Chart !== LazyChart) Real = window.Chart;  // chart.umd.min.js replaces window.Chart with itself
    if (!Real) return;
    waiting.forEach((c) => c.draw());
    waiting.clear();
  }
  window.Chart = LazyChart;
})();
