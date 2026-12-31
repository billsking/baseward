import { requestJson } from "./scope_api.js";
import { make, note, setBusy, openDialog, addFootButton } from "./scope_dialog.js";
import { compareArrays, newSource, hydrate, collectScope, parsePermissions, isExpansion, validScopeSnapshot } from "./scope_model.js?v=20261229.3";
import { openSimulation, renderDiff, grantRows, appendRows } from "./scope_review.js?v=20261231";
import { createPickers } from "./scope_pickers.js?v=20261230";

(function () {
  "use strict";

  var root = document.querySelector("[data-scope-picker]");
  if (!root) {
    return;
  }
  var tr = window.tr;

  var form = root.closest("form");
  var submitButton = form ? form.querySelector("[data-scope-submit]") : null;
  var conflictConfirm = root.querySelector("[data-scope-conflict-confirm]");
  var conflictMode =
    root.getAttribute("data-conflict") === "1" || Boolean(conflictConfirm);
  var payloadInput = root.querySelector('input[name="scope_payload"]');
  var csrfToken = root.getAttribute("data-csrf") || "";
  var defaultMode =
    root.getAttribute("data-default-mode") === "specified" ? "specified" : "all";
  var currentTokenId = root.getAttribute("data-token-id") || "";
  var diff = root.querySelector("[data-scope-diff]");
  var savedRows;

  var LIMITS = {
    datasources: 1000,
    tables: 10000,
    columns: 50000,
    payload: 2000000,
  };
  var TEMPLATE_KEY = "dbgw.scope.templates.v1";
  var dsListEl = root.querySelector("[data-ds-list]");
  var dsBulkEl = root.querySelector("[data-ds-bulk]");
  var summaryTextEl = root.querySelector("[data-scope-summary-text]");
  var countsEl = root.querySelector("[data-scope-counts]");
  var warningEl = root.querySelector("[data-scope-warning]");
  var allNoteEl = root.querySelector("[data-scope-all-note]");
  var limitsEl = root.querySelector("[data-scope-limits]");
  var formErrorEl = root.querySelector("[data-scope-form-error]");
  var noticeEl = root.querySelector("[data-scope-notice]");
  var modeInputs = root.querySelectorAll('input[name="scope_ds_mode"]');

  var metaList = [];
  var metaById = new Map();
  var {openTablePicker, openImport} = createPickers({metaById, ensureSource, render, csrfToken});

  var state = {
    mode: "all",
    sources: new Map(),
  };

  var initialPermissions;
  var initialKey = "";
  var submitting = false;

  // ---------------------------------------------------------------- helpers

  var noticeTimer = null;

  function clearError() {
    if (!formErrorEl) {
      return;
    }
    formErrorEl.hidden = true;
    formErrorEl.textContent = "";
  }

  function syncConflictGate() {
    if (!submitButton) {
      return;
    }
    submitButton.disabled = conflictConfirm ? !conflictConfirm.checked : false;
  }

  function showError(text) {
    if (!formErrorEl) {
      window.alert(text);
      return;
    }
    formErrorEl.textContent = text;
    formErrorEl.hidden = false;
    formErrorEl.scrollIntoView({ block: "nearest" });
    formErrorEl.focus({ preventScroll: true });
  }

  function showNotice(text) {
    if (!noticeEl) {
      return;
    }
    noticeEl.textContent = text;
    noticeEl.hidden = false;
    if (noticeTimer) {
      window.clearTimeout(noticeTimer);
    }
    noticeTimer = window.setTimeout(function () {
      noticeEl.hidden = true;
      noticeEl.textContent = "";
      noticeTimer = null;
    }, 6000);
  }

  function scopeSignature(payload) {
    return JSON.stringify({
      mode: state.mode,
      datasources: payload.datasources || [],
      tables: payload.tables || [],
      columns: payload.columns || [],
      unrestricted_tables: payload.unrestricted_tables || [],
      unrestricted_databases: payload.unrestricted_databases || [],
    });
  }

  function ensureSource(id) {
    var source = state.sources.get(id);
    if (!source) {
      source = newSource(true);
      state.sources.set(id, source);
    }
    return source;
  }

  // -------------------------------------------------------------- hydration

  function readMeta() {
    metaList = [];
    metaById.clear();
    root.querySelectorAll(".scope-ds").forEach(function (element) {
      var id = Number(element.getAttribute("data-ds-id"));
      if (!Number.isInteger(id) || id <= 0) {
        return;
      }
      var meta = {
        id: id,
        name: element.getAttribute("data-ds-name") || tr("scope.datasource_number", { id: id }),
        defaultDb: element.getAttribute("data-default-database") || "",
        enabled: element.getAttribute("data-enabled") !== "0",
        missing: element.getAttribute("data-missing") === "1",
        el: element,
      };
      metaList.push(meta);
      metaById.set(id, meta);
    });
  }

  function appendMissingRow(id) {
    var row = make("div", "scope-ds scope-ds-missing");
    row.setAttribute("data-ds-id", String(id));
    row.setAttribute("data-ds-name", tr("scope.datasource_number", { id: id }));
    row.setAttribute("data-default-database", "");
    row.setAttribute("data-enabled", "0");
    row.setAttribute("data-missing", "1");

    var line = make("div", "scope-ds-row");
    var label = make("label", "scope-check scope-ds-label");
    var checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "scope-ds-checkbox";
    checkbox.setAttribute("data-ds", String(id));
    label.appendChild(checkbox);
    label.appendChild(
      make("span", "scope-ds-name", tr("scope.datasource_number", { id: id }))
    );
    line.appendChild(label);
    line.appendChild(make("span", "scope-ds-meta", tr("scope.missing_meta")));
    line.appendChild(make("span", "badge badge-error", tr("scope.needs_attention")));
    line.appendChild(make("span", "scope-ds-mode", ""));
    line.appendChild(make("div", "scope-ds-actions"));
    row.appendChild(line);
    row.appendChild(
      make("div", "scope-ds-note", tr("scope.missing_note"))
    );

    if (dsListEl) {
      dsListEl.appendChild(row);
    }
    var meta = {
      id: id,
      name: tr("scope.datasource_number", { id: id }),
      defaultDb: "",
      enabled: false,
      missing: true,
      el: row,
    };
    metaList.push(meta);
    metaById.set(id, meta);
    return meta;
  }

  function validatePayload(payload) {
    if (state.mode === "specified" && !payload.datasources.length) {
      return tr("scope.validate_no_ds");
    }
    if (payload.datasources.length > LIMITS.datasources) {
      return tr("scope.validate_ds_limit", { limit: LIMITS.datasources });
    }
    if (payload.tables.length > LIMITS.tables) {
      return tr("scope.validate_table_limit", { limit: LIMITS.tables });
    }
    if (payload.columns.length > LIMITS.columns) {
      return tr("scope.validate_column_limit", { limit: LIMITS.columns });
    }
    if (JSON.stringify(payload).length > LIMITS.payload) {
      return tr("scope.validate_payload");
    }
    return null;
  }

  // ----------------------------------------------------------------- render

  function syncModeRadios() {
    Array.prototype.forEach.call(modeInputs, function (input) {
      input.checked = input.value === state.mode;
    });
  }

  function renderSourceRow(meta) {
    var source = state.sources.get(meta.id);
    var selected = Boolean(source && source.selected);
    var row = meta.el;
    row.classList.toggle(
      "scope-ds-selected",
      selected && state.mode === "specified"
    );
    row.classList.toggle(
      "scope-ds-restricted",
      Boolean(source && selected && source.tableMode === "none")
    );

    var checkbox = row.querySelector(".scope-ds-checkbox");
    if (checkbox) {
      checkbox.checked = selected;
    }
    var modeEl = row.querySelector("[data-ds-mode]");
    var noteEl = row.querySelector("[data-ds-note]");
    var buttons = row.querySelectorAll(
      "[data-ds-all], [data-ds-pick], [data-ds-import]"
    );

    var usable = state.mode === "specified" && selected && !meta.missing;
    Array.prototype.forEach.call(buttons, function (button) {
      button.disabled = !usable;
    });

    if (meta.missing) {
      if (modeEl) {
        modeEl.textContent = tr("scope.missing_mode");
        modeEl.className = "scope-ds-mode scope-ds-mode-error";
      }
      return;
    }

    var modeText = "";
    var noteText = "";
    var noteClass = "scope-ds-note";
    var modeClass = "scope-ds-mode";

    if (!selected || state.mode !== "specified") {
      modeText = tr("scope.mode_unselected");
    } else if (source.tableMode === "all") {
      modeText = tr("scope.mode_all_tables");
      noteText = tr("scope.mode_all_tables_note");
    } else if (source.tableMode === "none") {
      modeText = tr("scope.mode_no_tables");
      modeClass += " scope-ds-mode-error";
      noteText = tr("scope.mode_no_tables_note");
      noteClass += " scope-note-warning";
    } else {
      var grantCount = source.unrestrictedDatabases.size;
      modeText = grantCount
        ? tr("scope.whole_and_list", { db: grantCount, tables: source.tables.size })
        : tr("scope.list_only", { tables: source.tables.size });
      var fieldTables = 0;
      source.tables.forEach(function (entry) {
        if (entry.columnsMode === "list" && entry.columns.size) {
          fieldTables += 1;
        }
      });
      noteText = grantCount
        ? tr("scope.whole_list_note", { tables: fieldTables || 0 })
        : fieldTables
          ? tr("scope.field_note", { tables: fieldTables })
          : tr("scope.fields_open_note");
    }

    if (modeEl) {
      modeEl.textContent = modeText;
      modeEl.className = modeClass;
    }
    if (noteEl) {
      noteEl.textContent = noteText;
      noteEl.className = noteClass;
    }
    var allButton = row.querySelector("[data-ds-all]");
    if (allButton) {
      allButton.disabled = !usable || source.tableMode === "all";
    }
  }

  function renderSummary(payload) {
    if (state.mode === "all") {
      summaryTextEl.textContent = tr("scope.summary_all");
      countsEl.textContent = tr("scope.summary_all_note");
      warningEl.hidden = true;
      return;
    }

    var chosen = payload.datasources.length;
    var allCount = 0;
    var databaseCount = 0;
    var listCount = 0;
    var noneCount = 0;
    var fieldTableCount = 0;
    payload.datasources.forEach(function (id) {
      var source = state.sources.get(id);
      if (!source) {
        return;
      }
      if (source.tableMode === "all") {
        allCount += 1;
      } else if (source.tableMode === "none") {
        noneCount += 1;
      } else {
        listCount += 1;
        databaseCount += source.unrestrictedDatabases.size;
        source.tables.forEach(function (entry) {
          if (entry.columnsMode === "list" && entry.columns.size) {
            fieldTableCount += 1;
          }
        });
      }
    });

    summaryTextEl.textContent = chosen
      ? tr("scope.summary_selected", { n: chosen })
      : tr("scope.summary_none");
    countsEl.textContent = tr("scope.counts", {
      all: allCount,
      dbs: databaseCount,
      tables: payload.tables.length,
      list_ds: listCount,
      none: noneCount,
      cols: payload.columns.length,
      field_tables: fieldTableCount,
    });

    var warnings = [];
    if (!chosen) {
      warnings.push(tr("scope.warn_no_ds"));
    }
    if (noneCount) {
      warnings.push(tr("scope.warn_none", { n: noneCount }));
    }
    var missingSelected = 0;
    payload.datasources.forEach(function (id) {
      var meta = metaById.get(id);
      if (meta && meta.missing) {
        missingSelected += 1;
      }
    });
    if (missingSelected) {
      warnings.push(tr("scope.warn_missing", { n: missingSelected }));
    }
    warningEl.textContent = warnings.join(" ");
    warningEl.hidden = !warnings.length;
  }

  function renderLimits(payload) {
    if (!limitsEl) {
      return;
    }
    var text = tr("scope.limits", {
      ds: LIMITS.datasources.toLocaleString(),
      tables: LIMITS.tables.toLocaleString(),
      columns: LIMITS.columns.toLocaleString(),
    });
    if (
      payload.tables.length > LIMITS.tables * 0.8 ||
      payload.columns.length > LIMITS.columns * 0.8
    ) {
      text += tr("scope.limits_current", {
        tables: payload.tables.length,
        columns: payload.columns.length,
      });
    }
    limitsEl.textContent = text;
  }

  function render() {
    clearError();
    syncModeRadios();
    var specified = state.mode === "specified";
    if (dsListEl) {
      dsListEl.hidden = !specified;
    }
    if (dsBulkEl) {
      dsBulkEl.hidden = !specified;
    }
    if (allNoteEl) {
      allNoteEl.hidden = specified;
    }
    metaList.forEach(renderSourceRow);
    var payload = collectScope(state);
    renderSummary(payload);
    renderLimits(payload);
    if (diff) {
      var invalid = specified && !payload.datasources.length;
      renderDiff(diff, savedRows, payload, metaById, invalid,
        !invalid && isExpansion(initialPermissions, parsePermissions(payload)),
        conflictMode);
      if (conflictMode && !invalid && diff.hidden) {
        diff.hidden = false;
        diff.appendChild(note(tr("scope.conflict_same"), "muted"));
      }
    }
    payloadInput.value = JSON.stringify(payload);
  }

  // -------------------------------------------------------------- bulk edits

  function setMode(next) {
    if (next === state.mode) {
      syncModeRadios();
      return;
    }
    if (next === "all") {
      var payload = collectScope(state);
      var hasRestriction = Boolean(
        payload.datasources.length ||
          payload.tables.length ||
          payload.columns.length ||
          (payload.unrestricted_databases || []).length
      );
      if (
        hasRestriction &&
        !window.confirm(tr("scope.confirm_all"))
      ) {
        syncModeRadios();
        return;
      }
      state.mode = "all";
    } else {
      state.mode = "specified";
    }
    render();
  }

  function toggleSource(meta, checked) {
    var source = ensureSource(meta.id);
    if (checked) {
      source.selected = true;
      if (
        !source.tables.size &&
        !source.unrestrictedDatabases.size &&
        source.tableMode !== "none"
      ) {
        source.tableMode = "all";
      }
    } else {
      if (
        (source.tables.size || source.unrestrictedDatabases.size) &&
        !window.confirm(tr("scope.confirm_unselect", { name: meta.name }))
      ) {
        return false;
      }
      source.selected = false;
      source.tableMode = "all";
      source.tables = new Map();
      source.unrestrictedDatabases = new Set();
    }
    render();
    return true;
  }

  function setAllTables(meta) {
    var source = ensureSource(meta.id);
    source.selected = true;
    if (
      source.tableMode === "all" &&
      !source.unrestrictedDatabases.size &&
      !source.tables.size
    ) {
      render();
      return;
    }
    if (
      (source.tables.size || source.unrestrictedDatabases.size) &&
      !window.confirm(tr("scope.confirm_all_tables", { n: source.tables.size }))
    ) {
      return;
    }
    source.tableMode = "all";
    source.tables = new Map();
    source.unrestrictedDatabases = new Set();
    render();
  }

  function bulkSelectAllSources() {
    metaList.forEach(function (meta) {
      if (meta.missing) {
        return;
      }
      var source = ensureSource(meta.id);
      source.selected = true;
    });
    render();
  }

  function bulkInvertSources() {
    var dropsTables = false;
    metaList.forEach(function (meta) {
      if (meta.missing) {
        return;
      }
      var source = state.sources.get(meta.id);
      if (
        source &&
        source.selected &&
        (source.tables.size || source.unrestrictedDatabases.size)
      ) {
        dropsTables = true;
      }
    });
    if (
      dropsTables &&
      !window.confirm(tr("scope.confirm_invert"))
    ) {
      return;
    }
    metaList.forEach(function (meta) {
      if (meta.missing) {
        return;
      }
      var source = ensureSource(meta.id);
      if (source.selected) {
        source.selected = false;
        source.tableMode = "all";
        source.tables = new Map();
        source.unrestrictedDatabases = new Set();
      } else {
        source.selected = true;
        source.tableMode = "all";
      }
    });
    render();
  }

  function bulkClearSources() {
    var payload = collectScope(state);
    if (
      payload.datasources.length &&
      !window.confirm(tr("scope.confirm_clear"))
    ) {
      return;
    }
    state.sources.forEach(function (source) {
      source.selected = false;
      source.tableMode = "all";
      source.tables = new Map();
      source.unrestrictedDatabases = new Set();
    });
    render();
  }

  // ------------------------------------------------------------ copy/template

  function ensureMissingRows() {
    var missing = [];
    state.sources.forEach(function (source, id) {
      if (!metaById.has(id)) {
        missing.push(id);
      }
    });
    missing.forEach(appendMissingRow);
  }

  function applyScopeDict(raw, label) {
    var hydrated = hydrate(raw);
    state.mode = hydrated.mode;
    state.sources = hydrated.sources;
    ensureMissingRows();
    render();
    if (label) {
      showNotice(tr("scope.copied_applied", { label: label }));
    }
  }

  function openCopyDialog() {
    var revision = 0;
    var handle = openDialog({
      title: tr("scope.copy_title"),
      subtitle: tr("scope.copy_subtitle"),
      variant: "modal",
    });
    var dialogError = note("", "scope-note-warning");
    dialogError.setAttribute("role", "alert");
    dialogError.hidden = true;
    var box = make("div", "scope-template-list");
    box.appendChild(note(tr("scope.copy_loading"), "muted"));
    handle.body.appendChild(dialogError);
    handle.body.appendChild(box);
    addFootButton(handle, tr("scope.close"), "btn-secondary", handle.close);

    function setCopyError(text) {
      dialogError.textContent = text || "";
      dialogError.hidden = !text;
    }

    function loadPage(page) {
      var version = ++revision;
      requestJson("/admin/tokens/scope/presets?page=" + page)
        .then(function (data) {
          if (version !== revision || !handle.overlay.isConnected) return;
          box.textContent = "";
          var tokens = Array.isArray(data.tokens) ? data.tokens : [];
          if (!tokens.length) {
            box.appendChild(note(tr("scope.copy_empty"), "muted"));
            return;
          }
          tokens.forEach(function (token) {
            var row = make("div", "scope-template-row");
            var info = make("div", "scope-template-info");
            info.appendChild(
              make("strong", "", token.user_name || "Token #" + token.id)
            );
            info.appendChild(
              make(
                "span",
                "muted",
                " #" +
                  token.id +
                  " · " +
                  (token.enabled ? tr("scope.enabled") : tr("scope.disabled")) +
                  " · " +
                  token.summary
              )
            );
            if (currentTokenId && String(token.id) === currentTokenId) {
              info.appendChild(make("span", "badge", tr("scope.current_token")));
            }
            row.appendChild(info);

            var useButton = make(
              "button",
              "btn btn-small btn-secondary",
              tr("scope.copy")
            );
            useButton.type = "button";
            useButton.disabled =
              Boolean(currentTokenId) && String(token.id) === currentTokenId;
            useButton.addEventListener("click", function () {
              if (
                !window.confirm(
                  tr("scope.confirm_copy_token", {
                    name: token.user_name || "Token #" + token.id,
                  })
                )
              ) {
                return;
              }
              var request = ++revision;
              setBusy(useButton, true);
              requestJson("/admin/tokens/" + token.id + "/scope")
                .then(function (scopeData) {
                  if (request !== revision || !handle.overlay.isConnected) return;
                  if (!validScopeSnapshot(scopeData.scope)) throw new Error(tr("scope.invalid_snapshot"));
                  applyScopeDict(
                    scopeData.scope,
                    token.user_name || "Token #" + token.id
                  );
                  handle.close();
                })
                .catch(function (error) {
                  if (request !== revision || !handle.overlay.isConnected) return;
                  setCopyError(tr("scope.copy_failed", { error: error.message }));
                })
                .finally(function () { setBusy(useButton, false); });
            });
            row.appendChild(useButton);
            box.appendChild(row);
          });
          if (data.pages > 1) {
            [-1, 1].forEach(function (step) {
              var button = make("button", "btn btn-secondary", tr(step < 0 ? "scope.prev" : "scope.next"));
              button.type = "button";
              button.disabled = data.page + step < 1 || data.page + step > data.pages;
              button.addEventListener("click", function () { loadPage(data.page + step); });
              box.appendChild(button);
            });
          }
        })
        .catch(function (error) {
          if (version !== revision || !handle.overlay.isConnected) return;
          box.textContent = "";
          box.appendChild(
            note(
              tr("scope.load_failed", { error: error.message }),
              "scope-note-warning"
            )
          );
        });
    }
    loadPage(1);
  }

  function readTemplates() {
    try {
      var raw = window.localStorage.getItem(TEMPLATE_KEY);
      var parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter(item => item && typeof item === "object") : [];
    } catch (error) {
      return [];
    }
  }

  function writeTemplates(list) {
    try {
      window.localStorage.setItem(TEMPLATE_KEY, JSON.stringify(list));
      return true;
    } catch (error) {
      return false;
    }
  }

  function openTemplateDialog() {
    var handle = openDialog({
      title: tr("scope.template_title"),
      subtitle: tr("scope.template_subtitle"),
      variant: "modal",
    });

    var dialogError = note("", "scope-note-warning");
    dialogError.setAttribute("role", "alert");
    dialogError.hidden = true;
    handle.body.appendChild(dialogError);

    function setTemplateError(text) {
      dialogError.textContent = text || "";
      dialogError.hidden = !text;
    }

    var saveRow = make("div", "scope-inline-form");
    var nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.className = "scope-input";
    nameInput.placeholder = tr("scope.template_name_placeholder");
    nameInput.setAttribute("aria-label", tr("scope.template_name_placeholder"));
    nameInput.maxLength = 40;
    nameInput.addEventListener("input", function () {
      setTemplateError("");
    });
    saveRow.appendChild(nameInput);
    var saveButton = make(
      "button",
      "btn btn-small btn-primary",
      tr("scope.template_save")
    );
    saveButton.type = "button";
    saveRow.appendChild(saveButton);
    handle.body.appendChild(saveRow);

    var listBox = make("div", "scope-template-list");
    handle.body.appendChild(listBox);
    addFootButton(handle, tr("scope.close"), "btn-secondary", handle.close);

    function renderTemplates() {
      listBox.textContent = "";
      var templates = readTemplates();
      if (!templates.length) {
        listBox.appendChild(note(tr("scope.template_empty"), "muted"));
        return;
      }
      templates.forEach(function (template, index) {
        var row = make("div", "scope-template-row");
        var info = make("div", "scope-template-info");
        info.appendChild(
          make("strong", "", template.name || tr("scope.untitled"))
        );
        var payload = template.scope || {};
        var valid = validScopeSnapshot(payload);
        var fullAccess = valid && !payload.datasources.length;
        var summary = fullAccess ? tr("scope.global") : tr("scope.template_stats", {
          ds: (payload.datasources || []).length,
          tables: (payload.tables || []).length,
          columns: (payload.columns || []).length,
        });
        info.appendChild(make("span", "muted", valid ? summary : tr("scope.invalid_snapshot")));
        row.appendChild(info);

        var useButton = make(
          "button",
          "btn btn-small btn-secondary",
          tr("scope.apply")
        );
        useButton.type = "button";
        useButton.addEventListener("click", function () {
          if (!valid) {
            var empty = Array.isArray(payload.datasources) && !payload.datasources.length;
            setTemplateError(tr(empty ? "scope.validate_no_ds" : "scope.invalid_snapshot"));
            return;
          }
          if (
            !window.confirm(
              tr("scope.confirm_template_apply", {
                name: template.name || tr("scope.untitled"),
              })
            )
          ) {
            return;
          }
          applyScopeDict(
            template.scope,
            tr("scope.template_label", {
              name: template.name || tr("scope.untitled"),
            })
          );
          handle.close();
        });
        row.appendChild(useButton);

        var deleteButton = make(
          "button",
          "btn btn-small btn-danger",
          tr("scope.delete")
        );
        deleteButton.type = "button";
        deleteButton.addEventListener("click", function () {
          if (
            !window.confirm(
              tr("scope.confirm_template_delete", {
                name: template.name || tr("scope.untitled"),
              })
            )
          ) {
            return;
          }
          var next = readTemplates();
          next.splice(index, 1);
          if (writeTemplates(next)) {
            setTemplateError("");
            renderTemplates();
          } else {
            setTemplateError(tr("scope.storage_failed"));
          }
        });
        row.appendChild(deleteButton);
        listBox.appendChild(row);
      });
    }

    saveButton.addEventListener("click", function () {
      var name = nameInput.value.trim();
      if (!name) {
        setTemplateError(tr("scope.template_name_required"));
        nameInput.focus();
        return;
      }
      var payload = collectScope(state);
      var problem = validatePayload(payload);
      if (problem) {
        setTemplateError(problem);
        return;
      }
      var templates = readTemplates().filter(function (item) {
        return item.name !== name;
      });
      templates.unshift({
        name: name,
        savedAt: Date.now(),
        scope: payload,
      });
      if (writeTemplates(templates)) {
        setTemplateError("");
        nameInput.value = "";
        renderTemplates();
      } else {
        setTemplateError(tr("scope.storage_failed"));
      }
    });

    renderTemplates();
  }

  // ---------------------------------------------------------------- preview

  function tableLimitText(source) {
    if (source.tableMode === "all") {
      return tr("scope.preview_all_tables");
    }
    if (source.tableMode === "none") {
      return tr("scope.mode_no_tables");
    }
    var parts = [];
    if (source.unrestrictedDatabases.size) {
      parts.push(
        tr("scope.preview_whole", { n: source.unrestrictedDatabases.size })
      );
    }
    parts.push(tr("scope.preview_list", { n: source.tables.size }));
    return parts.join(" · ");
  }

  function openPreview() {
    var handle = openDialog({
      title: tr("scope.preview_title"),
      subtitle: tr("scope.preview_subtitle"),
      variant: "modal",
    });
    var box = make("div", "scope-preview");
    handle.body.appendChild(box);
    addFootButton(handle, tr("scope.close"), "btn-secondary", handle.close);

    if (state.mode === "all") {
      box.appendChild(note(tr("scope.preview_all"), "scope-note-warning"));
      return;
    }

    var payload = collectScope(state);
    if (!payload.datasources.length) {
      box.appendChild(note(tr("scope.preview_no_ds"), "muted"));
      return;
    }

    payload.datasources.forEach(function (id) {
      var meta = metaById.get(id);
      var source = state.sources.get(id);
      if (!source) {
        return;
      }
      var card = make("div", "scope-preview-card");
      card.appendChild(
        make("h5", "", meta ? meta.name : tr("scope.datasource_number", { id: id }))
      );
      card.appendChild(make("p", "", tableLimitText(source)));
      if (source.tableMode === "list") {
        var list = make("div", "scope-preview-tables");
        Array.from(source.unrestrictedDatabases)
          .sort()
          .forEach(function (db) {
            list.appendChild(
              make(
                "code",
                "scope-preview-line",
                tr("scope.whole_db_suffix", { db: db })
              )
            );
          });
        var entries = Array.from(source.tables.values()).sort(function (
          left,
          right
        ) {
          return compareArrays([left.db, left.table], [right.db, right.table]);
        });
        appendRows(list, entries, function (entry) {
          var text = entry.db + "." + entry.table;
          if (entry.columnsMode === "list" && entry.columns.size) {
            return text + " · " + Array.from(entry.columns.values()).sort().join(", ");
          }
          return text + " · " + tr("scope.all_columns");
        });
        card.appendChild(list);
      }
      box.appendChild(card);
    });
  }

  // Validate both snapshots before installing handlers that can change grants.
  function readSnapshot(text) {
    var raw = JSON.parse(text);
    // Only the server can supply the deny-all sentinel for a broken scope.
    if (raw?.datasources?.length === 1 && raw.datasources[0] === 0) return { datasources: [0] };
    if (!validScopeSnapshot(raw)) throw new Error(tr("scope.invalid_snapshot"));
    return raw;
  }

  var parsedInitial = null;
  var saved = null;
  try {
    var rawInitial = root.getAttribute("data-initial") || "";
    if (rawInitial || diff) parsedInitial = readSnapshot(rawInitial);
    if (diff && diff.dataset.saved) saved = readSnapshot(diff.dataset.saved);
  } catch (error) {
    root.querySelectorAll("button, input").forEach(control => { control.disabled = true; });
    showError(tr("scope.invalid_snapshot"));
    return;
  }

  // ---------------------------------------------------------------- events

  root.addEventListener("change", function (event) {
    var target = event.target;

    if (target === conflictConfirm || target.closest("[data-scope-conflict-confirm]")) {
      syncConflictGate();
      return;
    }

    if (target.classList.contains("scope-ds-checkbox")) {
      var row = target.closest(".scope-ds");
      var id = Number(row.getAttribute("data-ds-id"));
      var meta = metaById.get(id);
      if (!meta) {
        return;
      }
      if (!toggleSource(meta, target.checked)) {
        target.checked = true;
      }
      return;
    }

    var modeInput = target.closest('input[name="scope_ds_mode"]');
    if (modeInput && modeInput.checked) {
      setMode(modeInput.value);
    }
  });

  root.addEventListener("click", function (event) {
    var target = event.target;

    if (target.closest("[data-scope-to-specified]")) {
      setMode("specified");
      return;
    }
    if (target.closest("[data-ds-select-all]")) {
      bulkSelectAllSources();
      return;
    }
    if (target.closest("[data-ds-invert]")) {
      bulkInvertSources();
      return;
    }
    if (target.closest("[data-ds-clear]")) {
      bulkClearSources();
      return;
    }
    if (target.closest("[data-scope-copy]")) {
      openCopyDialog();
      return;
    }
    if (target.closest("[data-scope-template]")) {
      openTemplateDialog();
      return;
    }
    if (target.closest("[data-scope-preview]")) {
      openPreview();
      return;
    }
    if (target.closest("[data-scope-simulate]")) {
      var draft = collectScope(state);
      var problem = validatePayload(draft);
      if (problem) {
        showError(problem);
      } else {
        openSimulation(metaList, draft, state.mode, csrfToken);
      }
      return;
    }
    if (target.closest("[data-scope-reset]")) {
      var payload = collectScope(state);
      var hasRestriction = Boolean(
        payload.datasources.length ||
          payload.tables.length ||
          payload.columns.length ||
          (payload.unrestricted_databases || []).length
      );
      if (
        hasRestriction &&
        !window.confirm(tr("scope.confirm_reset"))
      ) {
        return;
      }
      state.mode = "all";
      state.sources = new Map();
      render();
      return;
    }

    var actionButton = target.closest(
      "[data-ds-all], [data-ds-pick], [data-ds-import]"
    );
    if (!actionButton) {
      return;
    }
    var row = actionButton.closest(".scope-ds");
    var id = Number(row && row.getAttribute("data-ds-id"));
    var meta = metaById.get(id);
    if (!meta || meta.missing) {
      return;
    }
    if (actionButton.hasAttribute("data-ds-all")) {
      setAllTables(meta);
    } else if (actionButton.hasAttribute("data-ds-pick")) {
      openTablePicker(id);
    } else {
      openImport(id);
    }
  });

  if (form) {
    form.addEventListener("submit", function (event) {
      if (conflictConfirm && !conflictConfirm.checked) {
        event.preventDefault();
        showError(tr("scope.conflict_required"));
        return;
      }
      var payload = collectScope(state);
      var problem = validatePayload(payload);
      if (problem) {
        event.preventDefault();
        showError(problem);
        return;
      }
      var next = parsePermissions(payload);
      if (isExpansion(initialPermissions, next)) {
        if (!window.confirm(tr("scope.confirm_expand"))) {
          event.preventDefault();
          return;
        }
      }
      var noneCount = 0;
      payload.datasources.forEach(function (id) {
        var source = state.sources.get(id);
        if (source && source.tableMode === "none") {
          noneCount += 1;
        }
      });
      if (
        noneCount &&
        !window.confirm(tr("scope.confirm_save_none", { n: noneCount }))
      ) {
        event.preventDefault();
        return;
      }
      payloadInput.value = JSON.stringify(payload);
      submitting = true;
    });
  }

  window.addEventListener("beforeunload", function (event) {
    if (!form || submitting) {
      return;
    }
    if (scopeSignature(collectScope(state)) !== initialKey) {
      event.preventDefault();
      event.returnValue = "";
      return "";
    }
    return undefined;
  });

  // -------------------------------------------------------------- bootstrap

  readMeta();

  var hydrated = hydrate(parsedInitial);
  state.mode = hydrated.mode;
  state.sources = hydrated.sources;
  if (state.mode === "all" && defaultMode === "specified") {
    state.mode = "specified";
  }
  ensureMissingRows();
  var initialPayload = collectScope(state);
  initialKey = scopeSignature(initialPayload);
  var baseline = saved ? hydrate(saved) : hydrated;
  var savedPayload = diff ? collectScope(baseline) : initialPayload;
  initialPermissions = parsePermissions(savedPayload);
  if (diff) {
    // A corrupt stored scope uses datasource 0 as a deny-all sentinel. Hydration
    // drops invalid IDs, so the resulting empty selection must not imply full access.
    if (baseline.mode === "specified" && !savedPayload.datasources.length) {
      initialPermissions.all = false;
      savedRows = new Map([["broken", tr("scope.broken")]]);
    } else {
      savedRows = grantRows(savedPayload, metaById);
    }
  }
  render();
  syncConflictGate();
})();
