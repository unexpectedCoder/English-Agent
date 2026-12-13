"use strict";

const el = (id) => document.getElementById(id);

const ui = {
  period: el("report-period"),
  message: el("report-message"),
  summary: el("report-summary"),
  stages: el("report-stages"),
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
