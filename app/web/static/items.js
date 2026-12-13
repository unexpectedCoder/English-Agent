"use strict";

const el = (id) => document.getElementById(id);

const ui = {
  searchForm: el("item-search-form"),
  search: el("item-search"),
  statusFilter: el("item-status-filter"),
  count: el("items-count"),
  list: el("items-list"),
  empty: el("items-empty"),
  loadMore: el("load-more-button"),
  status: el("status"),
};

const PAGE_SIZE = 50;

const ITEM_TYPE_LABELS = {
  word: "Word",
  expression: "Expression",
  collocation: "Collocation",
  idiom: "Idiom",
  phrasal_verb: "Phrasal verb",
  grammar: "Grammar",
  pronunciation: "Pronunciation",
  personal_error: "Personal error",
  topic: "Topic",
};

const STAGE_LABELS = {
  recognition: "Recognition",
  controlled: "Controlled",
  guided: "Guided",
  spontaneous: "Spontaneous",
  delayed: "Delayed",
};

const STATUS_LABELS = {
  new: "New",
  learning: "Learning",
  maintained: "Maintained",
  archived: "Archived",
};

// Mirrors SUPPORTED_TARGET_TYPES in app/drill_service.py; text drills do not
// exist for pronunciation or topic items yet.
const PRACTISE_TYPES = new Set([
  "word",
  "expression",
  "collocation",
  "idiom",
  "phrasal_verb",
  "grammar",
  "personal_error",
]);

const STAGE_OPTIONS = Object.entries(STAGE_LABELS);
const STATUS_OPTIONS = Object.entries(STATUS_LABELS);

let items = [];
let hasMore = false;
let editingId = null;
let searchTimer = null;
let loadGeneration = 0;

function setStatus(message) {
  if (message) {
    ui.status.textContent = message;
    ui.status.hidden = false;
  } else {
    ui.status.textContent = "";
    ui.status.hidden = true;
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined && text !== null) {
    node.textContent = text;
  }
  return node;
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

function selectControl(options, selected) {
  const select = element("select", "item-input");
  for (const [value, label] of options) {
    const option = element("option", null, label);
    option.value = value;
    if (value === selected) {
      option.selected = true;
    }
    select.append(option);
  }
  return select;
}

function addField(container, labelText, control) {
  const label = element("label", "field");
  label.append(element("span", "field-label", labelText), control);
  container.append(label);
}

function buildQuery(offset) {
  const params = new URLSearchParams();
  const search = ui.search.value.trim();
  if (search) {
    params.set("q", search);
  }
  if (ui.statusFilter.value) {
    params.set("learning_status", ui.statusFilter.value);
  }
  params.set("limit", String(PAGE_SIZE));
  if (offset) {
    params.set("offset", String(offset));
  }
  return params.toString();
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try {
    data = await response.json();
  } catch (_error) {
    data = null;
  }
  if (!response.ok) {
    const detail = data && data.detail ? data.detail : "Something went wrong.";
    throw new Error(detail);
  }
  return data;
}

function render() {
  ui.list.replaceChildren();
  for (const item of items) {
    ui.list.append(
      editingId === item.id ? buildEditor(item) : buildCard(item),
    );
  }

  const hasItems = items.length > 0;
  ui.count.hidden = !hasItems;
  if (hasItems) {
    ui.count.textContent =
      items.length === 1 ? "1 item" : `${items.length} items`;
  }

  ui.empty.hidden = hasItems;
  if (!hasItems) {
    const filtering = Boolean(
      ui.search.value.trim() || ui.statusFilter.value,
    );
    ui.empty.textContent = filtering
      ? "No items match this search."
      : "No items yet. Add a word or phrase from the practice screen.";
  }

  ui.loadMore.hidden = !hasMore;
}

function canPractise(item) {
  return item.status !== "archived" && PRACTISE_TYPES.has(item.item_type);
}

function buildCard(item) {
  const card = element("article", "item-card");

  const header = element("div", "item-card-header");
  header.append(element("h2", "item-value", item.value));
  header.append(
    element(
      "span",
      "item-type",
      ITEM_TYPE_LABELS[item.item_type] || item.item_type,
    ),
  );
  card.append(header);

  if (item.definition_en) {
    card.append(element("p", "item-definition", item.definition_en));
  }
  if (item.explanation_en) {
    card.append(element("p", "item-note", item.explanation_en));
  }

  const meta = [
    STAGE_LABELS[item.stage] || item.stage,
    STATUS_LABELS[item.status] || item.status,
  ];
  const due = formatDate(item.next_review_at);
  if (due) {
    meta.push(`Next review ${due}`);
  }
  card.append(element("p", "item-meta", meta.join(" · ")));

  const actions = element("div", "item-card-actions");
  if (canPractise(item)) {
    const practise = element("button", "primary", "Practise");
    practise.type = "button";
    practise.addEventListener("click", () => {
      window.location.assign(`/app?item=${item.id}`);
    });
    actions.append(practise);
  }
  const edit = element("button", "secondary", "Edit");
  edit.type = "button";
  edit.addEventListener("click", () => {
    editingId = item.id;
    setStatus("");
    render();
  });
  const remove = element("button", "secondary danger", "Delete");
  remove.type = "button";
  remove.addEventListener("click", () => deleteItem(item));
  actions.append(edit, remove);
  card.append(actions);

  return card;
}

function buildEditor(item) {
  const form = element("form", "item-editor");
  form.noValidate = true;

  const valueInput = element("input", "item-input");
  valueInput.type = "text";
  valueInput.maxLength = 500;
  valueInput.value = item.value;
  addField(form, "Word or phrase", valueInput);

  const definition = element("textarea", "item-text");
  definition.rows = 3;
  definition.value = item.definition_en || "";
  addField(form, "Meaning", definition);

  const explanation = element("textarea", "item-text");
  explanation.rows = 3;
  explanation.value = item.explanation_en || "";
  addField(form, "Note", explanation);

  const stage = selectControl(STAGE_OPTIONS, item.stage);
  addField(form, "Stage", stage);

  const status = selectControl(STATUS_OPTIONS, item.status);
  addField(form, "Status", status);

  const actions = element("div", "item-card-actions");
  const save = element("button", "primary", "Save");
  save.type = "submit";
  const cancel = element("button", "secondary", "Cancel");
  cancel.type = "button";
  cancel.addEventListener("click", () => {
    editingId = null;
    setStatus("");
    render();
  });
  actions.append(save, cancel);
  form.append(actions);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    saveItem(item, {
      valueInput,
      definition,
      explanation,
      stage,
      status,
    });
  });

  return form;
}

async function saveItem(item, fields) {
  const value = fields.valueInput.value.trim();
  if (!value) {
    setStatus("Give the word or phrase a name first.");
    fields.valueInput.focus();
    return;
  }

  const payload = {
    value,
    definition_en: fields.definition.value.trim() || null,
    explanation_en: fields.explanation.value.trim() || null,
    stage: fields.stage.value,
    status: fields.status.value,
  };

  setStatus("");
  try {
    const updated = await requestJson(`/items/${item.id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    const index = items.findIndex((entry) => entry.id === item.id);
    if (index !== -1) {
      items[index] = updated;
    }
    editingId = null;
    render();
    setStatus("Saved.");
  } catch (error) {
    setStatus(error.message || "The item could not be saved.");
  }
}

async function deleteItem(item) {
  const confirmed = window.confirm(
    `Delete "${item.value}"? This also removes its practice history.`,
  );
  if (!confirmed) {
    return;
  }

  setStatus("");
  try {
    const response = await fetch(`/items/${item.id}`, { method: "DELETE" });
    if (!response.ok) {
      throw new Error("The item could not be deleted.");
    }
    items = items.filter((entry) => entry.id !== item.id);
    if (editingId === item.id) {
      editingId = null;
    }
    render();
    setStatus("Deleted.");
  } catch (_error) {
    setStatus("The item could not be deleted.");
  }
}

async function loadItems({ reset }) {
  const generation = ++loadGeneration;
  const offset = reset ? 0 : items.length;

  if (reset) {
    editingId = null;
    hasMore = false;
  }

  setStatus("");
  ui.loadMore.disabled = true;

  try {
    const data = await requestJson(`/items?${buildQuery(offset)}`);
    if (generation !== loadGeneration) {
      return;
    }
    const page = Array.isArray(data) ? data : [];
    items = reset ? page : items.concat(page);
    hasMore = page.length === PAGE_SIZE;
    render();
  } catch (_error) {
    if (generation !== loadGeneration) {
      return;
    }
    if (reset) {
      items = [];
      hasMore = false;
      ui.list.replaceChildren();
      ui.count.hidden = true;
      ui.empty.hidden = true;
      ui.loadMore.hidden = true;
    }
    setStatus(
      "Your words could not be loaded. Check your connection and try again.",
    );
  } finally {
    if (generation === loadGeneration) {
      ui.loadMore.disabled = false;
      ui.loadMore.hidden = !hasMore;
    }
  }
}

ui.search.addEventListener("input", () => {
  window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(() => loadItems({ reset: true }), 250);
});

ui.statusFilter.addEventListener("change", () => loadItems({ reset: true }));

ui.searchForm.addEventListener("submit", (event) => {
  event.preventDefault();
  window.clearTimeout(searchTimer);
  loadItems({ reset: true });
});

ui.loadMore.addEventListener("click", () => loadItems({ reset: false }));

loadItems({ reset: true });
