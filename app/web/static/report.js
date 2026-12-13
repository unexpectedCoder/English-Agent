"use strict";

const el = (id) => document.getElementById(id);

const ui = {
  period: el("report-period"),
  message: el("report-message"),
  summary: el("report-summary"),
  stages: el("report-stages"),
  items: el("report-items"),
  itemsEmpty: el("report-items-empty"),
  trend: el("report-trend"),
  due: el("report-due"),
  dueStages: el("report-due-stages"),
  errors: el("report-errors"),
  errorsEmpty: el("report-errors-empty"),
  attention: el("report-attention"),
  attentionEmpty: el("report-attention-empty"),
  status: el("status"),
};

const STAGE_LABELS = {
  recognition: "Recognition",
  controlled: "Controlled",
  guided: "Guided",
  spontaneous: "Spontaneous",
  delayed: "Delayed",
};

function setStatus(message) {
  if (message) {
    ui.status.textContent = message;
    ui.status.hidden = false;
  } else {
    ui.status.textContent = "";
    ui.status.hidden = true;
  }
}

function formatDate(value) {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return date.toISOString().slice(0, 10);
}

function addRow(list, label, value) {
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = String(value);
  list.append(term, detail);
}

function formatRate(rate) {
  if (rate === null || rate === undefined) {
    return "No assessable answers";
  }
  return `${Math.round(rate * 100)}%`;
}

function formatTrendRate(rate) {
  if (rate === null || rate === undefined) {
    return "no assessable answers";
  }
  return `${Math.round(rate * 100)}% success`;
}

function countLabel(count, singular, plural) {
  return `${count} ${count === 1 ? singular : plural}`;
}

function activityText(entry) {
  const details = [];
  if (entry.success) {
    details.push(countLabel(entry.success, "success", "successes"));
  }
  if (entry.partial_success) {
    details.push(countLabel(entry.partial_success, "partial", "partials"));
  }
  if (entry.failure) {
    details.push(countLabel(entry.failure, "failure", "failures"));
  }
  if (entry.not_assessable) {
    details.push(`${entry.not_assessable} not assessable`);
  }
  const attempts = countLabel(entry.attempts, "attempt", "attempts");
  const breakdown = details.length ? ` (${details.join(", ")})` : "";
  const stage = STAGE_LABELS[entry.stage] || entry.stage;
  return `${entry.value} · ${stage} — ${attempts}${breakdown}`;
}

function trendText(point) {
  const date = formatDate(point.period_start);
  const attempts = point.attempts ?? 0;
  if (!attempts) {
    return `${date} — no practice`;
  }
  const words = countLabel(point.items_reviewed ?? 0, "word", "words");
  const attemptsLabel = countLabel(attempts, "attempt", "attempts");
  const rate = formatTrendRate(point.success_rate);
  return `${date} — ${attemptsLabel}, ${rate}, ${words}`;
}

function render(report) {
  const period = report.period || {};
  ui.period.textContent =
    `${formatDate(period.start)} to ${formatDate(period.end)}`;
  ui.message.textContent = report.message || "";

  const attempts = report.attempts || {};
  ui.summary.replaceChildren();
  addRow(ui.summary, "Attempts", attempts.total ?? 0);
  addRow(ui.summary, "Success", attempts.success ?? 0);
  addRow(ui.summary, "Partial success", attempts.partial_success ?? 0);
  addRow(ui.summary, "Failure", attempts.failure ?? 0);
  addRow(ui.summary, "Not assessable", attempts.not_assessable ?? 0);
  addRow(ui.summary, "Success rate", formatRate(report.success_rate));
  addRow(ui.summary, "Items reviewed", report.items_reviewed ?? 0);

  const stages = report.items_by_stage || {};
  ui.stages.replaceChildren();
  let stageRows = 0;
  for (const [key, count] of Object.entries(stages)) {
    if (!count) {
      continue;
    }
    addRow(ui.stages, STAGE_LABELS[key] || key, count);
    stageRows += 1;
  }
  if (!stageRows) {
    addRow(ui.stages, "No items", 0);
  }

  const activity = report.item_activity || [];
  ui.items.replaceChildren();
  for (const entry of activity) {
    const row = document.createElement("li");
    row.textContent = activityText(entry);
    ui.items.append(row);
  }
  ui.itemsEmpty.hidden = activity.length > 0;

  const trend = report.trend || [];
  ui.trend.replaceChildren();
  for (const point of trend) {
    const row = document.createElement("li");
    row.textContent = trendText(point);
    ui.trend.append(row);
  }

  const due = report.due_forecast || {};
  const dueTotal = due.total ?? 0;
  ui.due.textContent =
    dueTotal === 0
      ? "No items are due next week."
      : dueTotal === 1
        ? "1 item is due next week."
        : `${dueTotal} items are due next week.`;
  ui.dueStages.replaceChildren();
  for (const [key, count] of Object.entries(due.by_stage || {})) {
    if (!count) {
      continue;
    }
    addRow(ui.dueStages, STAGE_LABELS[key] || key, count);
  }

  const patterns = report.error_patterns || [];
  ui.errors.replaceChildren();
  for (const pattern of patterns) {
    const row = document.createElement("li");
    row.textContent =
      `${pattern.original} → ${pattern.correction} (×${pattern.count})`;
    ui.errors.append(row);
  }
  ui.errorsEmpty.hidden = patterns.length > 0;

  const attention = report.items_needing_attention || [];
  ui.attention.replaceChildren();
  for (const item of attention) {
    const row = document.createElement("li");
    const failures = item.failures_in_window || 0;
    const suffix = failures ? ` — ${failures} this week` : "";
    row.textContent =
      `${item.value} (${item.failed_uses} failed uses)${suffix}`;
    ui.attention.append(row);
  }
  ui.attentionEmpty.hidden = attention.length > 0;
}

async function loadReport() {
  setStatus("");
  try {
    const response = await fetch("/reports/weekly", {
      headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      throw new Error("The report could not be loaded.");
    }
    render(await response.json());
  } catch (_error) {
    setStatus(
      "The report is not available right now. Check your connection and try again.",
    );
  }
}

loadReport();
