/* Draws a report's chart from the data in #chart-data (bar, line or pie). */
(function () {
  "use strict";
  var node = document.getElementById("chart-data");
  var canvas = document.getElementById("report-chart");
  if (!node || !canvas || !window.Chart) return;
  var data = JSON.parse(node.textContent);
  var colors = ["#4b5721", "#c1ff72", "#6b7785", "#d97706", "#2563eb", "#7c3aed", "#db2777", "#0d9488", "#b45309", "#374151"];
  var type = data.type === "pie" ? "pie" : (data.type === "line" ? "line" : "bar");
  new Chart(canvas, {
    type: type,
    data: {
      labels: data.labels,
      datasets: [{
        label: data.name,
        data: data.values,
        backgroundColor: type === "pie" ? data.labels.map(function (_, i) { return colors[i % colors.length]; }) : "#4b5721",
        borderColor: type === "line" ? "#4b5721" : undefined,
        tension: 0.2
      }]
    },
    options: {
      responsive: true,
      plugins: {legend: {display: type === "pie"}},
      scales: type === "pie" ? {} : {y: {beginAtZero: true, ticks: {precision: 0}}}
    }
  });
})();
