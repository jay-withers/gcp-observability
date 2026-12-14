// Draws every [data-chart] element as stacked bars from the JSON in #chart-data.
// A static file so the CSP's script-src 'self' covers it with no nonce.
(function () {
  "use strict";
  var source = document.getElementById("chart-data");
  if (!source || typeof echarts === "undefined") return;
  var charts = JSON.parse(source.textContent);
  var instances = [];

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }
  function shortDate(iso) {
    var d = new Date(iso + "T00:00:00Z");
    return d.toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
  }
  function axis(extra) {
    return Object.assign({
      axisLine: { lineStyle: { color: token("--axis") } },
      axisTick: { show: false },
      axisLabel: { color: token("--muted"), fontSize: 11 },
      splitLine: { lineStyle: { color: token("--grid") } },
    }, extra);
  }
  function option(chart) {
    return {
      textStyle: { fontFamily: getComputedStyle(document.body).fontFamily, color: token("--ink-2") },
      grid: { left: 8, right: 8, top: 28, bottom: 4, containLabel: true },
      legend: { top: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: token("--ink-2") } },
      tooltip: {
        valueFormatter: chart.money ? function (v) { return chart.money + Number(v).toFixed(2); } : undefined,
        trigger: "axis", axisPointer: { type: "shadow" }, confine: true,
        backgroundColor: token("--surface"), borderColor: token("--axis"),
        textStyle: { color: token("--ink"), fontSize: 12 },
      },
      xAxis: axis({ type: "category", data: chart.labels || chart.dates.map(shortDate), splitLine: { show: false } }),
      // Counts step in whole numbers; spend is often pennies.
      yAxis: axis(Object.assign({ type: "value", minInterval: chart.money ? 0 : 1 }, chart.money && {
        axisLabel: {
          color: token("--muted"), fontSize: 11,
          formatter: function (v) { return (v < 0 ? "-" : "") + chart.money + Math.abs(v); },
        },
      })),
      series: chart.series.map(function (s) {
        return {
          name: s.name, type: "bar", stack: "all", barMaxWidth: 18,
          // A border on an empty bar would paint over the baseline.
          data: s.data.map(function (v) { return v || { value: 0, itemStyle: { borderWidth: 0 } }; }),
          itemStyle: { color: token(s.token), borderColor: token("--surface"), borderWidth: 1 },
        };
      }),
    };
  }
  function draw() {
    instances.forEach(function (i) { i.dispose(); });
    instances = [];
    document.querySelectorAll("[data-chart]").forEach(function (el) {
      var data = charts[el.getAttribute("data-chart")];
      if (!data) return;
      var chart = echarts.init(el, null, { renderer: "svg" });
      chart.setOption(option(data));
      instances.push(chart);
    });
  }

  draw();
  var pending;
  window.addEventListener("resize", function () {
    clearTimeout(pending);
    pending = setTimeout(function () { instances.forEach(function (i) { i.resize(); }); }, 150);
  });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
})();
