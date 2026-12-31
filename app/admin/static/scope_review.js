import { requestJson } from "./scope_api.js";
import { make, note, openDialog, addFootButton } from "./scope_dialog.js";

const tr = window.tr;

export function appendRows(container, entries, label) {
  let offset = 0;
  const more = make("button", "btn btn-small btn-secondary");
  more.type = "button";
  function appendPage() {
    more.remove();
    for (const entry of entries.slice(offset, offset + 100)) {
      container.append(make("code", "scope-preview-line", label(entry)));
    }
    offset += 100;
    if (offset < entries.length) {
      more.textContent = tr("scope.more_rows", { n: entries.length - offset });
      container.append(more);
    }
  }
  more.addEventListener("click", appendPage);
  appendPage();
}

// Compare grant entries, not enumerated schema objects. A wildcard also covers future objects.
export function grantRows(payload, meta) {
  const rows = new Map();
  if (!payload.datasources.length) {
    rows.set("global", tr("scope.global"));
    return rows;
  }
  const used = new Set();
  const restricted = new Set();
  function add(kind, path, suffix = "") {
    const [id, ...parts] = path;
    used.add(id);
    const name = meta.get(id)?.name || tr("scope.datasource_number", { id });
    const key = kind === "column" ? [...path.slice(0, 3), path[3].toLowerCase()] : path;
    rows.set(JSON.stringify([kind, ...key]), [name, ...parts, suffix].filter(Boolean).join(" › "));
  }
  for (const id of payload.unrestricted_tables) add("source", [id], tr("scope.all_databases"));
  for (const path of payload.unrestricted_databases) add("database", path, tr("scope.mode_all_tables"));
  for (const path of payload.columns) {
    restricted.add(JSON.stringify(path.slice(0, 3)));
    add("column", path);
  }
  for (const path of payload.tables) {
    if (!restricted.has(JSON.stringify(path))) add("table", path, tr("scope.all_columns"));
  }
  for (const id of payload.datasources) {
    if (!used.has(id)) add("empty", [id], tr("scope.none"));
  }
  return rows;
}

export function renderDiff(box, saved, payload, meta, invalid, widening, conflict = false) {
  box.replaceChildren();
  if (invalid) {
    box.hidden = false;
    box.append(note(tr("scope.validate_no_ds"), "scope-note-warning"));
    return;
  }
  const draft = grantRows(payload, meta);
  const grid = make("div", "scope-diff-grid");
  function group(key, rows, other, sign, style) {
    const changes = [];
    rows.forEach((label, id) => { if (!other.has(id)) changes.push(label); });
    if (!changes.length) return;
    const section = make("section", "scope-preview-card");
    section.append(make("h5", style, tr(key, { n: changes.length })));
    appendRows(section, changes, text => sign + " " + text);
    grid.append(section);
  }
  group("scope.added", draft, saved, "+", "scope-note-success");
  group("scope.removed", saved, draft, "−", "scope-note-warning");
  box.hidden = !grid.childElementCount;
  if (box.hidden) return;
  box.append(make("strong", "", tr(conflict ? "scope.conflict_diff" : "scope.diff")));
  if (widening) box.append(note(tr("scope.widening"), "scope-note-warning"));
  box.append(grid);
}

function showResult(box, data) {
  if (data.allowed === false) {
    box.replaceChildren(make("strong", "scope-note-warning", tr("scope.denied") + " · " + data.code),
      note(data.message));
    return;
  }
  if (data.allowed !== true || !Array.isArray(data.masked)) throw new Error(tr("scope.check_error"));
  box.replaceChildren(make("strong", "scope-note-success", tr("scope.allowed")));
  if (data.rewritten) box.append(note(tr("scope.rewritten")));
  if (!data.masking_complete) {
    box.append(note(tr("scope.unknown_mask"), "scope-note-warning"));
  } else if (!data.masked.length) {
    box.append(note(tr("scope.no_mask")));
  } else {
    box.append(note(tr("scope.masked")));
    appendRows(box, data.masked, item =>
      "#" + item.position + " " + item.name + " · " + tr("scope.strategy_" + item.strategy));
  }
}

export function openSimulation(sources, payload, mode, csrf) {
  const handle = openDialog({ title: tr("scope.check"), subtitle: tr("scope.check_hint"), variant: "modal" });
  const row = make("div", "form-row scope-check-fields");
  const source = make("select");
  const database = make("select");
  const sql = make("textarea", "scope-textarea");
  sql.rows = 5;
  sql.maxLength = 65536;
  sql.spellcheck = false;
  sql.placeholder = "SELECT …";
  const result = make("div", "scope-check-result");
  result.setAttribute("role", "status");
  function field(text, input) {
    const label = make("label", "field grow");
    label.append(make("span", "", text), input);
    return label;
  }
  row.append(field(tr("scope.source"), source), field(tr("scope.database"), database));
  handle.body.append(row, field("SQL", sql), result);
  addFootButton(handle, tr("scope.close"), "btn-secondary", handle.close);
  const run = addFootButton(handle, tr("scope.check"), "btn-primary", check);
  const available = sources.filter(item => !item.missing && item.enabled);
  for (const item of available) source.add(new Option(item.name, item.id));
  // Keep no-table sources selectable for denial checks, but start on a usable grant.
  const grantedSources = new Set(payload.unrestricted_tables || []);
  for (const [id] of payload.unrestricted_databases || []) grantedSources.add(id);
  for (const [id] of payload.tables) grantedSources.add(id);
  const selected = available.find(item => grantedSources.has(item.id))
    || available.find(item => payload.datasources.includes(item.id));
  if (selected) source.value = selected.id;

  let databaseVersion = 0;
  let checkVersion = 0;
  function reset() {
    checkVersion++;
    result.replaceChildren();
    run.disabled = !sql.value.trim() || !database.value;
  }
  function failure(error) {
    result.replaceChildren(note(error.message || tr("scope.check_error"), "scope-note-warning"));
  }
  async function loadDatabases() {
    const version = ++databaseVersion;
    database.replaceChildren();
    database.disabled = true;
    reset();
    const item = available.find(item => item.id === Number(source.value));
    if (!item) {
      failure(new Error(tr("scope.no_source")));
      return;
    }
    database.add(new Option(tr("scope.loading"), ""));
    try {
      const data = await requestJson("/admin/tokens/scope/databases?datasource_id=" + item.id);
      if (version !== databaseVersion) return;
      database.replaceChildren();
      const options = data.databases.length ? data.databases : [{ name: item.defaultDb }];
      const names = options.map(db => db.name);
      for (const db of options) {
        database.add(new Option(db.description ? db.name + " · " + db.description : db.name, db.name));
      }
      const grants = [...(payload.unrestricted_databases || []), ...payload.tables];
      const granted = new Set(grants.filter(path => path[0] === item.id).map(path => path[1]));
      const preferred = names.filter(name => granted.has(name));
      const choices = preferred.length ? preferred : names;
      database.value = choices.includes(item.defaultDb) ? item.defaultDb : choices[0];
      database.disabled = false;
      reset();
    } catch (error) {
      if (version !== databaseVersion) return;
      database.replaceChildren();
      failure(error);
    }
  }
  async function check() {
    const version = ++checkVersion;
    run.disabled = true;
    result.replaceChildren(note(tr("scope.loading")));
    try {
      const response = await requestJson("/admin/tokens/scope/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({
          scope_ds_mode: mode, scope_payload: JSON.stringify(payload),
          datasource_id: Number(source.value), database: database.value, sql: sql.value,
        }),
      });
      if (version === checkVersion) {
        showResult(result, response);
        result.scrollIntoView({ block: "nearest" });
      }
    } catch (error) {
      if (version === checkVersion) failure(error);
    } finally {
      if (version === checkVersion) run.disabled = false;
    }
  }
  source.addEventListener("change", loadDatabases);
  database.addEventListener("change", reset);
  sql.addEventListener("input", () => { if (!database.disabled) reset(); });
  loadDatabases();
  sql.focus();
}
