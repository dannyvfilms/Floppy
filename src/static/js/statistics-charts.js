(function () {
// Keep a floating chart popup inside the viewport. A popup centered on a bar near
// the screen edge otherwise hangs off the page and makes it scroll sideways.
function placeChartTooltip(tooltipEl, context) {
  const margin = 8;
  const rect = context.chart.canvas.getBoundingClientRect();
  const viewportWidth = document.documentElement.clientWidth;
  // Fixed width first, so measuring does not depend on where the popup sits.
  tooltipEl.style.width = "max-content";
  tooltipEl.style.maxWidth = viewportWidth - margin * 2 + "px";
  const half = tooltipEl.offsetWidth / 2;
  const centerX = Math.min(
    Math.max(rect.left + context.tooltip.caretX, margin + half),
    viewportWidth - margin - half
  );
  tooltipEl.style.opacity = 1;
  tooltipEl.style.position = "absolute";
  tooltipEl.style.left = centerX + window.scrollX + "px";
  tooltipEl.style.top = rect.top + window.scrollY + context.tooltip.caretY + "px";
  tooltipEl.style.transform = "translate(-50%, -100%)";
  tooltipEl.style.pointerEvents = "none";
}

// React islands ([data-props-id] hosts) replace the legacy chart markup inside
// them as soon as they mount, and island-reveal.css keeps that markup hidden
// until then. Drawing those charts on every visit was wasted work (14 Chart.js
// charts, thrown away a moment later). They
// are drawn only if an island has still not mounted when its fallback is
// revealed (the four-second fail-safe), so a page whose bundle fails to load
// still shows its charts.
var STATISTICS_ISLANDS = "[data-statistics-sections-root], [data-statistics-summary-root]";

function statisticsChartLookup(scope) {
  return function (id) {
    const element = document.getElementById(id);
    // Data blocks (<script type="application/json">) are always readable.
    if (!element || element.tagName === "SCRIPT") return element;
    const host = element.closest(STATISTICS_ISLANDS);
    if (scope === "fallback") {
      return host && !host.hasAttribute("data-react-mounted") ? element : null;
    }
    return host ? null : element;
  };
}

function initStatisticsCharts(scope) {
  // "page" draws everything outside the React islands; "fallback" draws only
  // inside islands that never mounted (see startStatisticsCharts below).
  const page = scope !== "fallback";
  const byId = statisticsChartLookup(scope);
  if (typeof Chart === "undefined") {
    return;
  }
  Chart.register(ChartDataLabels);
  // Labels are also backend data keys: translate only at the display boundary.
  function chartDisplayLabel(value) {
    const labels = {
      "TV Show": gettext("TV Show"),
      "TV Shows": gettext("TV Shows"),
      "TV Season": gettext("TV Season"),
      "Movie": gettext("Movie"),
      "Movies": gettext("Movies"),
      "Anime": gettext("Anime"),
      "Music": gettext("Music"),
      "Podcast": gettext("Podcast"),
      "Podcasts": gettext("Podcasts"),
      "Book": gettext("Book"),
      "Books": gettext("Books"),
      "Comic": gettext("Comic"),
      "Comics": gettext("Comics"),
      "Comic Issue": gettext("Comic Issue"),
      "Board Game": gettext("Board Game"),
      "Board Games": gettext("Board Games"),
      "Game": gettext("Game"),
      "Games": gettext("Games"),
      "Manga": gettext("Manga"),
      "Completed": gettext("Completed"),
      "In progress": gettext("In progress"),
      "Planning": gettext("Planning"),
      "Paused": gettext("Paused"),
      "Dropped": gettext("Dropped"),
      "Repeating": gettext("Repeating"),
      "Other": gettext("Other"),
      "Unknown": gettext("Unknown"),
      "Items": gettext("Items"),
      "Plays": gettext("Plays"),
      "Episodes": gettext("Episodes"),
      "Chapters": gettext("Chapters"),
      "Pages": gettext("Pages"),
      "Hours": gettext("Hours"),
      "Minutes": gettext("Minutes"),
      "Movie Plays": gettext("Movie Plays"),
      "Episode Plays": gettext("Episode Plays"),
      "Anime Plays": gettext("Anime Plays"),
      "Music Plays": gettext("Music Plays"),
      "Podcast Plays": gettext("Podcast Plays"),
      "Pages Read": gettext("Pages Read"),
      "Chapters Read": gettext("Chapters Read"),
    };
    return labels[value] || value;
  }
  function chartEscapeHtml(value) {
    return String(value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }


  // Resolved once per chart-init pass so custom HTML tooltips (built via
  // inline styles, not Tailwind classes) follow the current light/dark theme.
  function chartThemeColor(varName, fallback) {
    var value = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
    return value || fallback;
  }
  var CHART_TOOLTIP_BG = chartThemeColor("--color-panel", "#1f2937");
  var CHART_TOOLTIP_BORDER = chartThemeColor("--color-surface-border", "rgba(255,255,255,0.1)");
  var CHART_TOOLTIP_TEXT = chartThemeColor("--color-text", "#f3f4f6");

  // Destroy charts from a previous visit (their canvases were detached by a
  // boosted body swap) before creating new instances.
  if (page) (window.__floppyStatsCharts || []).forEach(function (chart) {
    try {
      chart.destroy();
    } catch (error) {
      console.debug("[stats] failed to destroy stale chart", error);
    }
  });
  if (page) window.__floppyStatsCharts = [];

  // Custom external tooltip for bar charts
  function customBarTooltip(context) {
    // External custom tooltip
    let tooltipEl = document.getElementById("chartjs-tooltip");

    // Create element if it doesn't exist
    if (!tooltipEl) {
      tooltipEl = document.createElement("div");
      tooltipEl.id = "chartjs-tooltip";
      document.body.appendChild(tooltipEl);
    }

    // Hide if no tooltip
    const tooltipModel = context.tooltip;
    if (tooltipModel.opacity === 0) {
      tooltipEl.style.opacity = 0;
      return;
    }

    // Set Text
    if (tooltipModel.body) {
      const chart = context.chart;
      const dataIndex = tooltipModel.dataPoints[0].dataIndex;
      const title = tooltipModel.title[0] || "";

      function fmt(v) {
        const n = Number(v) || 0;
        return n.toLocaleString(document.documentElement.lang || undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
      }

      let html = '<div style="font-weight:600;margin-bottom:6px;color:' + CHART_TOOLTIP_TEXT + '">' + chartEscapeHtml(title) + "</div>";
      chart.data.datasets.forEach((dataset) => {
        const raw = Number(dataset.data[dataIndex]) || 0;
        if (raw > 0) {
          const bgColor = dataset.backgroundColor;
          const label = chartDisplayLabel(dataset.label || "");
          html +=
            '<div style="display:flex;align-items:center;gap:6px;margin-top:4px">' +
            '<span style="width:10px;height:10px;border-radius:2px;background:' +
            bgColor +
            ';flex-shrink:0"></span>' +
            "<span>" + chartEscapeHtml(label) + ": " + fmt(raw) + "</span>" +
            "</div>";
        }
      });

      tooltipEl.innerHTML = html;
    }

    placeChartTooltip(tooltipEl, context);
  }

  // Common configuration for bar charts
  const barChartConfig = {
    responsive: true,
    maintainAspectRatio: false,
    scales: {
      x: {
        stacked: true,
        grid: { color: "rgba(255, 255, 255, 0.1)" },
        ticks: { color: "#D1D5DB" },
      },
      y: {
        stacked: true,
        beginAtZero: true,
        grid: { color: "rgba(255, 255, 255, 0.1)" },
        ticks: { color: "#D1D5DB", precision: 0 },
      },
    },
    plugins: {
      legend: {
        position: "bottom",
        labels: {
          color: "#D1D5DB",
          padding: 20,
          boxWidth: 12,
          boxHeight: 12,
          usePointStyle: true,
          pointStyle: "rectRounded",
          textAlign: "center",
          font: {
            size: 12,
            lineHeight: 0.1,
          },
        },
      },
      tooltip: {
        enabled: false, // Disable default tooltip
        mode: "index",
        external: customBarTooltip,
      },
      // Disable datalabels for bar charts
      datalabels: {
        display: false,
      },
    },
    interaction: {
      mode: "index",
      intersect: false,
    },
  };

  // Helper function to process stacked bar data
  function processBarData(chartData) {
    return {
      labels: chartData.labels.map(chartDisplayLabel),
      datasets: chartData.datasets
        .map((dataset) => ({
          label: chartDisplayLabel(dataset.label),
          source_label: dataset.label,
          media_type: dataset.media_type,
          data: dataset.data,
          backgroundColor: dataset.background_color,
          borderColor: "rgba(255, 255, 255, 0.1)",
          borderRadius: 6,
          borderWidth: 1,
        }))
        .filter((dataset) => dataset.data.some((value) => value > 0)),
    };
  }

  // Helper function to safely initialize charts
  function initializeChartIfExists(elementId, chartType, data, options) {
    const element = byId(elementId);
    if (element) {
      const chart = new Chart(element.getContext("2d"), {
        type: chartType,
        data: data,
        options: options,
      });
      window.__floppyStatsCharts.push(chart);
      return chart;
    }
    return null;
  }

  function initializeSingleSeriesBarChart(canvasId, dataElementId) {
    const dataElement = byId(dataElementId);
    if (!dataElement) {
      return null;
    }

    const rawData = JSON.parse(dataElement.textContent || "null");
    if (!rawData || !rawData.labels || rawData.labels.length === 0) {
      return null;
    }

    const chartOptions = JSON.parse(JSON.stringify(barChartConfig));
    chartOptions.scales.x.stacked = false;
    chartOptions.scales.y.stacked = false;
    if (chartOptions.plugins && chartOptions.plugins.legend) {
      chartOptions.plugins.legend.display = false;
    }

    return initializeChartIfExists(
      canvasId,
      "bar",
      processBarData(rawData),
      chartOptions,
    );
  }

  initializeSingleSeriesBarChart(
    "gameHoursByYearChart",
    "game_hours_by_year"
  );
  initializeSingleSeriesBarChart(
    "gameHoursByMonthChart",
    "game_hours_by_month"
  );
  // Custom initialization for gameDailyAverageChart with band-level game tooltip
  (function initGameDailyAverageChart() {
    const dataEl = byId("game_daily_average");
    if (!dataEl) return;
    const rawData = JSON.parse(dataEl.textContent || "null");
    if (!rawData || !rawData.labels || rawData.labels.length === 0) return;

    const topGamesByBand = rawData.top_games_per_band || {};

    function gameDailyAverageTooltip(context) {
      let tooltipEl = document.getElementById("chartjs-tooltip");
      if (!tooltipEl) {
        tooltipEl = document.createElement("div");
        tooltipEl.id = "chartjs-tooltip";
        document.body.appendChild(tooltipEl);
      }

      const tooltipModel = context.tooltip;
      if (tooltipModel.opacity === 0) {
        tooltipEl.style.opacity = 0;
        return;
      }

      if (tooltipModel.body) {
        const bandLabel = tooltipModel.title[0] || "";
        const bandGames = topGamesByBand[bandLabel] || [];

        let html = '<div style="font-weight:600;margin-bottom:6px;color:' + CHART_TOOLTIP_TEXT + '">' + chartEscapeHtml(interpolate(gettext("Avg/day: %(band)s"), { band: bandLabel }, true)) + "</div>";
        bandGames.forEach(function (game, idx) {
          html +=
            '<div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:4px">' +
            '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:160px">' +
            (idx + 1) +
            ". " +
            chartEscapeHtml(game.title || gettext("Unknown")) +
            "</span>" +
            '<span style="font-weight:600;white-space:nowrap">' +
            (game.formatted_daily_average || "") +
            "</span>" +
            "</div>";
        });

        tooltipEl.innerHTML = html;
      }

      placeChartTooltip(tooltipEl, context);
    }

    const chartOptions = JSON.parse(JSON.stringify(barChartConfig));
    chartOptions.scales.x.stacked = false;
    chartOptions.scales.y.stacked = false;
    if (chartOptions.plugins && chartOptions.plugins.legend) {
      chartOptions.plugins.legend.display = false;
    }
    chartOptions.plugins.tooltip = {
      enabled: false,
      mode: "index",
      intersect: false,
      external: gameDailyAverageTooltip,
    };

    initializeChartIfExists(
      "gameDailyAverageChart",
      "bar",
      processBarData(rawData),
      chartOptions
    );
  })();

  // Music consumption charts

  // Podcast charts

  // Video charts

  // The ring sits outside the islands; the fallback pass leaves it alone.
  if (page) (function initFeaturedPersonRing() {
    let featuredPersonRingChart = null;
    let featuredPersonRingCanvas = null;

    function readFeaturedPersonPct() {
      const el = document.getElementById("featured_person_pct");
      if (!el) return 0;
      try {
        return Number(JSON.parse(el.textContent || "0")) || 0;
      } catch (_) {
        return 0;
      }
    }

    window.renderFeaturedPersonRing = function (pct) {
      const canvas = document.getElementById("featuredPersonRingChart");
      const centerEl = document.getElementById("featuredPersonRingCenter");
      if (!canvas) {
        if (featuredPersonRingChart) {
          featuredPersonRingChart.destroy();
        }
        featuredPersonRingChart = null;
        featuredPersonRingCanvas = null;
        return;
      }
      const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
      const data = [clamped, Math.max(0, 100 - clamped)];
      const colors = ["#6366f1", "rgba(255,255,255,0.07)"];

      if (centerEl) {
        centerEl.innerHTML =
          '<span style="font-size:1rem;font-weight:700;color:' + CHART_TOOLTIP_TEXT + ';line-height:1.2">' +
          clamped.toFixed(1).replace(/\.0$/, "") + "%</span>" +
          '<span style="font-size:0.6rem;color:#9ca3af;line-height:1.2">' + chartEscapeHtml(gettext("of titles")) + '</span>';
      }

      if (featuredPersonRingChart && featuredPersonRingCanvas !== canvas) {
        featuredPersonRingChart.destroy();
        featuredPersonRingChart = null;
        featuredPersonRingCanvas = null;
      }

      if (featuredPersonRingChart) {
        featuredPersonRingChart.data.datasets[0].data = data;
        featuredPersonRingChart.data.datasets[0].backgroundColor = colors;
        featuredPersonRingChart.update();
        return;
      }

      featuredPersonRingChart = new Chart(canvas.getContext("2d"), {
        type: "doughnut",
        data: { labels: ["Featured", "Other"], datasets: [{ data: data, backgroundColor: colors }] },
        options: {
          responsive: true,
          maintainAspectRatio: true,
          cutout: "68%",
          plugins: {
            legend: { display: false },
            datalabels: { display: false },
            tooltip: { enabled: false },
          },
          elements: { arc: { borderWidth: 1, borderColor: "rgba(0,0,0,0.15)" } },
        },
      });
      featuredPersonRingCanvas = canvas;
      window.__floppyStatsCharts.push(featuredPersonRingChart);
    };

    if (document.getElementById("featuredPersonRingChart")) {
      window.renderFeaturedPersonRing(readFeaturedPersonPct());
    }
  })();

  window.dispatchEvent(new CustomEvent("stats-charts-initialized"));
}

function startStatisticsCharts() {
  initStatisticsCharts("page");
  const hosts = Array.from(document.querySelectorAll(STATISTICS_ISLANDS));
  if (!hosts.length) return;
  // Same delay as island-reveal.css. A host that was swapped away (boosted
  // navigation) is not connected any more and is ignored.
  setTimeout(function () {
    const unmounted = hosts.some(function (host) {
      return host.isConnected && !host.hasAttribute("data-react-mounted");
    });
    if (unmounted) initStatisticsCharts("fallback");
  }, 4000);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", startStatisticsCharts, { once: true });
} else {
  // Script was injected after DOM load (e.g. boosted navigation swap).
  startStatisticsCharts();
}
})();
