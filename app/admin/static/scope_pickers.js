import { requestJson } from "./scope_api.js";
import { make, note, setBusy, openDialog, addFootButton } from "./scope_dialog.js";
import { tableKey, columnKey, compareArrays, cloneTables, newTableEntry } from "./scope_model.js";

const tr = window.tr;

function createPickers({metaById, ensureSource, render, csrfToken}) {
  var TABLE_PAGE = 50;
  var COLUMN_PAGE = 200;
  var IMPORT_LIMIT = 2000;
  // ------------------------------------------------------------ table picker

  function openTablePicker(sourceId) {
    var meta = metaById.get(sourceId);
    if (!meta) {
      return;
    }
    var source = ensureSource(sourceId);
    if (!source.selected) {
      source.selected = true;
      render();
    }

    var draft = cloneTables(source.tables);
    var draftMode = source.tableMode === "all" ? "all" : "list";
    var selectedStale = true;
    var view = {
      list: [],
      total: 0,
      offset: 0,
      hasMore: false,
      q: "",
      database: "",
      match: "table",
      loading: false,
      error: "",
      tab: "results",
      selectedShown: TABLE_PAGE,
      controller: null,
      timer: null,
      busyButton: null,
    };

    var handle = openDialog({
      title: tr("scope.table_picker_title", { name: meta.name }),
      subtitle: tr("scope.table_picker_subtitle", {
        db: meta.defaultDb || tr("scope.not_set"),
      }),
      count: "",
      backdropClose: false,
    });
    handle.dialog.classList.add("scope-dialog-wide");

    var modeBar = make("div", "scope-mode");
    var allLabel = make("label", "scope-mode-option");
    var allRadio = document.createElement("input");
    allRadio.type = "radio";
    allRadio.name = "scope_table_mode";
    allRadio.value = "all";
    allRadio.checked = draftMode === "all";
    allLabel.appendChild(allRadio);
    allLabel.appendChild(make("span", "", tr("scope.mode_all_tables")));
    allLabel.appendChild(make("small", "", tr("scope.mode_all_tables_short")));

    var listLabel = make("label", "scope-mode-option");
    var listRadio = document.createElement("input");
    listRadio.type = "radio";
    listRadio.name = "scope_table_mode";
    listRadio.value = "list";
    listRadio.checked = draftMode === "list";
    listLabel.appendChild(listRadio);
    listLabel.appendChild(make("span", "", tr("scope.mode_list_tables")));
    listLabel.appendChild(make("small", "", tr("scope.mode_list_tables_short")));

    modeBar.appendChild(allLabel);
    modeBar.appendChild(listLabel);
    handle.body.appendChild(modeBar);

    var toolbar = make("div", "scope-toolbar");
    var searchInput = document.createElement("input");
    searchInput.type = "search";
    searchInput.className = "scope-input scope-search";
    searchInput.placeholder = tr("scope.search_tables_placeholder");
    searchInput.setAttribute("aria-label", tr("scope.search_tables_placeholder"));
    toolbar.appendChild(searchInput);

    var databaseSelect = document.createElement("select");
    databaseSelect.className = "scope-input scope-select";
    databaseSelect.setAttribute("aria-label", tr("scope.database_filter"));
    toolbar.appendChild(databaseSelect);

    var matchSelect = document.createElement("select");
    matchSelect.className = "scope-input scope-select";
    matchSelect.setAttribute("aria-label", tr("scope.match_filter"));
    matchSelect.appendChild(new Option(tr("scope.match_table"), "table"));
    matchSelect.appendChild(new Option(tr("scope.match_column"), "column"));
    toolbar.appendChild(matchSelect);

    var searchButton = make("button", "btn btn-small btn-secondary", tr("scope.search"));
    searchButton.type = "button";
    toolbar.appendChild(searchButton);
    handle.body.appendChild(toolbar);

    var bulk = make("div", "scope-bulk");
    var pickCurrent = make(
      "button",
      "btn btn-small btn-secondary",
      tr("scope.pick_current")
    );
    var unpickCurrent = make(
      "button",
      "btn btn-small btn-secondary",
      tr("scope.unpick_current")
    );
    var invertCurrent = make(
      "button",
      "btn btn-small btn-secondary",
      tr("scope.invert_current")
    );
    var clearAll = make("button", "btn btn-small btn-secondary", tr("scope.clear_selected"));
    var grantAll = make("button", "btn btn-small btn-secondary", tr("scope.grant_all_tables"));
    [pickCurrent, unpickCurrent, invertCurrent, clearAll, grantAll].forEach(
      function (button) {
        button.type = "button";
        bulk.appendChild(button);
      }
    );
    handle.body.appendChild(bulk);

    var tabBar = make("div", "scope-tabs");
    var resultsTab = make("button", "scope-tab active", tr("scope.results_tab"));
    var selectedTab = make("button", "scope-tab", tr("scope.selected_tab", { n: 0 }));
    resultsTab.type = "button";
    selectedTab.type = "button";
    tabBar.appendChild(resultsTab);
    tabBar.appendChild(selectedTab);
    var totalNote = make("span", "scope-tabs-note muted", "");
    tabBar.appendChild(totalNote);
    handle.body.appendChild(tabBar);

    var resultsBox = make("div", "scope-table-list");
    var selectedBox = make("div", "scope-table-list scope-table-selected-list");
    selectedBox.hidden = true;
    handle.body.appendChild(resultsBox);
    handle.body.appendChild(selectedBox);

    var loadMore = make(
      "button",
      "btn btn-small btn-secondary scope-load-more",
      tr("scope.load_more")
    );
    loadMore.type = "button";
    loadMore.hidden = true;
    handle.body.appendChild(loadMore);
    var selectedMore = make(
      "button",
      "btn btn-small btn-secondary scope-load-more",
      tr("scope.show_more_selected")
    );
    selectedMore.type = "button";
    selectedMore.hidden = true;
    handle.body.appendChild(selectedMore);

    var status = note("", "muted");
    handle.body.appendChild(status);

    addFootButton(handle, tr("scope.cancel"), "btn-secondary", handle.close);
    addFootButton(handle, tr("scope.apply"), "btn-primary", applyDraft);

    function updateCounts() {
      handle.setCount(tr("scope.selected_tables", { n: draft.size }));
      selectedTab.textContent = tr("scope.selected_tab", { n: draft.size });
      var active = draftMode === "list";
      pickCurrent.disabled = !active || !view.list.length;
      unpickCurrent.disabled = !active || !view.list.length;
      invertCurrent.disabled = !active || !view.list.length;
      clearAll.disabled = !active || !draft.size;
      searchInput.disabled = !active;
      databaseSelect.disabled = !active;
      matchSelect.disabled = !active;
      searchButton.disabled = !active;
    }

    function tableRow(item) {
      var key = tableKey(item.database, item.table);
      var row = make("div", "scope-table-row");
      var label = make("label", "scope-check scope-table-label");
      var checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.className = "scope-table-checkbox";
      checkbox.checked = draft.has(key);
      label.appendChild(checkbox);
      label.appendChild(make("code", "", item.database + "." + item.table));
      if (item.comment) {
        label.appendChild(make("span", "scope-table-comment", item.comment));
      }
      row.appendChild(label);

      if (Array.isArray(item.matched_columns) && item.matched_columns.length) {
        var chips = make("div", "scope-table-field");
        item.matched_columns.forEach(function (column) {
          chips.appendChild(make("code", "", column.column));
        });
        row.appendChild(chips);
      }

      var entry = draft.get(key);
      if (entry && entry.columnsMode === "list" && entry.columns.size) {
        row.appendChild(
          make("span", "badge badge-warning", tr("scope.badge_columns", { n: entry.columns.size }))
        );
      }

      var fieldButton = make("button", "btn btn-small btn-secondary", tr("scope.field_button"));
      fieldButton.type = "button";
      fieldButton.disabled = !checkbox.checked;
      fieldButton.addEventListener("click", function () {
        var current = draft.get(key);
        if (!current) {
          return;
        }
        openFields(sourceId, current, function () {
          renderResults();
          if (view.tab === "selected") {
            renderSelected();
          }
          updateCounts();
        });
      });
      row.appendChild(fieldButton);

      checkbox.addEventListener("change", function () {
        if (checkbox.checked) {
          if (!draft.has(key)) {
            draft.set(key, newTableEntry(item.database, item.table));
          }
        } else {
          draft.delete(key);
        }
        row.classList.toggle("scope-table-selected", checkbox.checked);
        fieldButton.disabled = !checkbox.checked;
        var badge = row.querySelector(".badge-warning");
        if (badge) {
          badge.parentNode.removeChild(badge);
        }
        updateCounts();
        selectedStale = true;
        if (view.tab === "selected") {
          renderSelected();
        }
      });

      if (checkbox.checked) {
        row.classList.add("scope-table-selected");
      }
      return row;
    }

    function renderResults() {
      resultsBox.textContent = "";
      if (view.error) {
        resultsBox.appendChild(note(view.error, "scope-note-warning"));
      }
      if (!view.list.length && !view.loading && !view.error) {
        resultsBox.appendChild(
          note(
            view.q || view.database
              ? tr("scope.no_matching_tables")
              : tr("scope.no_tables"),
            "muted"
          )
        );
      }
      view.list.forEach(function (item) {
        resultsBox.appendChild(tableRow(item));
      });
      loadMore.hidden = !view.hasMore;
      var loaded = view.list.length;
      totalNote.textContent = view.total
        ? loaded < view.total
          ? tr("scope.total_tables_loaded", { total: view.total, loaded: loaded })
          : tr("scope.total_tables", { total: view.total })
        : "";
    }

    function renderSelected() {
      selectedStale = false;
      selectedBox.textContent = "";
      var entries = Array.from(draft.values()).sort(function (left, right) {
        return compareArrays([left.db, left.table], [right.db, right.table]);
      });
      if (!entries.length) {
        selectedBox.appendChild(note(tr("scope.none_selected_tables"), "muted"));
      } else {
        entries.slice(0, view.selectedShown).forEach(function (entry) {
          selectedBox.appendChild(
            tableRow({ database: entry.db, table: entry.table, comment: "" })
          );
        });
      }
      selectedMore.hidden = entries.length <= view.selectedShown;
    }

    function switchTab(tab) {
      view.tab = tab;
      resultsTab.classList.toggle("active", tab === "results");
      selectedTab.classList.toggle("active", tab === "selected");
      resultsBox.hidden = tab !== "results";
      selectedBox.hidden = tab !== "selected";
      loadMore.hidden = tab !== "results" || !view.hasMore;
      if (tab === "selected" && selectedStale) {
        renderSelected();
      }
      selectedMore.hidden =
        tab !== "selected" || draft.size <= view.selectedShown;
    }

    function updateDatabases(databases) {
      if (!Array.isArray(databases) || !databases.length) {
        return;
      }
      var current = view.database;
      databaseSelect.textContent = "";
      databaseSelect.appendChild(new Option(tr("scope.all_databases"), ""));
      databases.forEach(function (item) {
        var label = item.database + (item.description ? " · " + item.description : "");
        databaseSelect.appendChild(new Option(label + " (" + item.total + ")", item.database));
      });
      databaseSelect.value = current;
    }

    function fetchPage(reset, trigger) {
      if (!reset && view.loading) {
        return;
      }
      if (reset) {
        if (view.controller) {
          view.controller.abort();
        }
        view.offset = 0;
        view.list = [];
        view.error = "";
      }
      view.loading = true;
      status.textContent = tr("scope.loading");
      if (view.busyButton) {
        setBusy(view.busyButton, false);
        view.busyButton = null;
      }
      var busyButton =
        trigger === "more" ? loadMore : trigger === "search" ? searchButton : null;
      if (busyButton) {
        setBusy(busyButton, true);
        view.busyButton = busyButton;
      }
      var controller = window.AbortController ? new AbortController() : null;
      view.controller = controller;
      var params = new URLSearchParams();
      params.set("datasource_id", String(sourceId));
      params.set("offset", String(view.offset));
      params.set("limit", String(TABLE_PAGE));
      params.set("match", view.match);
      if (view.q) {
        params.set("q", view.q);
      }
      if (view.database) {
        params.set("database", view.database);
      }
      requestJson("/admin/tokens/scope/tables?" + params.toString(), {
        signal: controller ? controller.signal : undefined,
      })
        .then(function (data) {
          view.total = Number(data.total) || 0;
          view.hasMore = Boolean(data.has_more);
          view.list = view.list.concat(
            Array.isArray(data.tables) ? data.tables : []
          );
          view.offset = view.list.length;
          updateDatabases(data.databases);
          view.error = "";
          status.textContent = "";
          renderResults();
          updateCounts();
        })
        .catch(function (error) {
          if (error && error.name === "AbortError") {
            return;
          }
          view.error = tr("scope.load_failed", { error: error.message });
          status.textContent = "";
          renderResults();
        })
        .then(function () {
          if (view.controller === controller) {
            view.controller = null;
            view.loading = false;
            if (busyButton && view.busyButton === busyButton) {
              setBusy(busyButton, false);
              view.busyButton = null;
            }
          }
        });
    }

    function scheduleSearch() {
      if (view.timer) {
        window.clearTimeout(view.timer);
      }
      view.timer = window.setTimeout(function () {
        view.timer = null;
        view.q = searchInput.value.trim();
        fetchPage(true);
      }, 300);
    }

    function setDraftMode(next) {
      if (next !== draftMode) {
        if (next === "all" && draft.size) {
          if (
            !window.confirm(tr("scope.confirm_draft_all", { n: draft.size }))
          ) {
            allRadio.checked = false;
            listRadio.checked = true;
            return;
          }
          draft.clear();
        }
        draftMode = next;
      }
      allRadio.checked = draftMode === "all";
      listRadio.checked = draftMode === "list";
      bulk.hidden = draftMode !== "list";
      toolbar.hidden = draftMode !== "list";
      tabBar.hidden = draftMode !== "list";
      resultsBox.hidden = draftMode !== "list" || view.tab !== "results";
      selectedBox.hidden = draftMode !== "list" || view.tab !== "selected";
      loadMore.hidden =
        draftMode !== "list" || view.tab !== "results" || !view.hasMore;
      selectedMore.hidden = draftMode !== "list" || view.tab !== "selected";
      status.textContent =
        draftMode === "all" ? tr("scope.draft_all_note") : "";
      if (draftMode === "list") {
        if (!view.list.length && !view.loading && !view.error) {
          fetchPage(true);
        }
        renderResults();
      }
      updateCounts();
    }

    function applyDraft() {
      if (draftMode === "all") {
        if (
          source.tableMode === "all" &&
          !source.unrestrictedDatabases.size &&
          !source.tables.size
        ) {
          handle.close();
          return;
        }
        if (
          (source.tables.size || source.unrestrictedDatabases.size) &&
          !window.confirm(tr("scope.draft_apply_all", { n: source.tables.size }))
        ) {
          return;
        }
        source.tableMode = "all";
        source.tables = new Map();
        source.unrestrictedDatabases = new Set();
        handle.close();
        render();
        return;
      }
      if (!draft.size) {
        if (source.tableMode === "none" && !source.unrestrictedDatabases.size) {
          handle.close();
          return;
        }
        if (
          !window.confirm(tr("scope.confirm_no_tables"))
        ) {
          return;
        }
        source.tableMode = "none";
        source.tables = new Map();
        source.unrestrictedDatabases = new Set();
        handle.close();
        render();
        return;
      }
      var narrowedDatabases = [];
      draft.forEach(function (entry) {
        if (
          source.unrestrictedDatabases.has(entry.db) &&
          narrowedDatabases.indexOf(entry.db) === -1
        ) {
          narrowedDatabases.push(entry.db);
        }
      });
      if (
        narrowedDatabases.length &&
        !window.confirm(
          tr("scope.confirm_narrow_dbs", {
            dbs: narrowedDatabases.join(tr("list_separator")),
          })
        )
      ) {
        return;
      }
      narrowedDatabases.forEach(function (db) {
        source.unrestrictedDatabases.delete(db);
      });
      source.tableMode = "list";
      source.tables = cloneTables(draft);
      handle.close();
      render();
    }

    allRadio.addEventListener("change", function () {
      if (allRadio.checked) {
        setDraftMode("all");
      }
    });
    listRadio.addEventListener("change", function () {
      if (listRadio.checked) {
        setDraftMode("list");
      }
    });
    searchInput.addEventListener("input", scheduleSearch);
    searchButton.addEventListener("click", function () {
      view.q = searchInput.value.trim();
      fetchPage(true, "search");
    });
    databaseSelect.addEventListener("change", function () {
      view.database = databaseSelect.value;
      fetchPage(true);
    });
    matchSelect.addEventListener("change", function () {
      view.match = matchSelect.value;
      if (view.match === "column" && !searchInput.value.trim()) {
        view.match = "table";
        matchSelect.value = "table";
      }
      fetchPage(true);
    });
    resultsTab.addEventListener("click", function () {
      switchTab("results");
    });
    selectedTab.addEventListener("click", function () {
      switchTab("selected");
    });
    loadMore.addEventListener("click", function () {
      fetchPage(false, "more");
    });
    selectedMore.addEventListener("click", function () {
      view.selectedShown += TABLE_PAGE;
      renderSelected();
    });
    pickCurrent.addEventListener("click", function () {
      view.list.forEach(function (item) {
        var key = tableKey(item.database, item.table);
        if (!draft.has(key)) {
          draft.set(key, newTableEntry(item.database, item.table));
        }
      });
      renderResults();
      selectedStale = true;
      updateCounts();
    });
    unpickCurrent.addEventListener("click", function () {
      view.list.forEach(function (item) {
        draft.delete(tableKey(item.database, item.table));
      });
      renderResults();
      selectedStale = true;
      updateCounts();
    });
    invertCurrent.addEventListener("click", function () {
      view.list.forEach(function (item) {
        var key = tableKey(item.database, item.table);
        if (draft.has(key)) {
          draft.delete(key);
        } else {
          draft.set(key, newTableEntry(item.database, item.table));
        }
      });
      renderResults();
      selectedStale = true;
      updateCounts();
    });
    clearAll.addEventListener("click", function () {
      if (!draft.size) {
        return;
      }
      if (!window.confirm(tr("scope.confirm_clear_draft", { n: draft.size }))) {
        return;
      }
      draft.clear();
      renderResults();
      selectedStale = true;
      updateCounts();
    });
    grantAll.addEventListener("click", function () {
      allRadio.checked = true;
      setDraftMode("all");
    });

    setDraftMode(draftMode);
    updateCounts();
  }

  // ------------------------------------------------------------ field picker

  function openFields(sourceId, entry, onChange) {
    var meta = metaById.get(sourceId);
    var mode = entry.columnsMode === "list" ? "list" : "all";
    var picked = new Map(entry.columns);
    var view = {
      list: [],
      total: 0,
      offset: 0,
      hasMore: false,
      q: "",
      loading: false,
      error: "",
      controller: null,
      timer: null,
      busyButton: null,
    };

    var handle = openDialog({
      title: tr("scope.field_picker_title", { target: entry.db + "." + entry.table }),
      subtitle: meta ? tr("scope.field_picker_subtitle", { name: meta.name }) : "",
      variant: "modal",
      count: "",
      backdropClose: false,
    });

    var modeBar = make("div", "scope-mode");
    var allLabel = make("label", "scope-mode-option");
    var allRadio = document.createElement("input");
    allRadio.type = "radio";
    allRadio.name = "scope_column_mode";
    allRadio.value = "all";
    allRadio.checked = mode === "all";
    allLabel.appendChild(allRadio);
    allLabel.appendChild(make("span", "", tr("scope.all_columns")));
    allLabel.appendChild(make("small", "", tr("scope.all_columns_short")));

    var listLabel = make("label", "scope-mode-option");
    var listRadio = document.createElement("input");
    listRadio.type = "radio";
    listRadio.name = "scope_column_mode";
    listRadio.value = "list";
    listRadio.checked = mode === "list";
    listLabel.appendChild(listRadio);
    listLabel.appendChild(make("span", "", tr("scope.list_columns")));
    listLabel.appendChild(make("small", "", tr("scope.list_columns_short")));

    modeBar.appendChild(allLabel);
    modeBar.appendChild(listLabel);
    handle.body.appendChild(modeBar);

    var toolbar = make("div", "scope-toolbar");
    var searchInput = document.createElement("input");
    searchInput.type = "search";
    searchInput.className = "scope-input scope-search";
    searchInput.placeholder = tr("scope.search_columns_placeholder");
    searchInput.setAttribute("aria-label", tr("scope.search_columns_placeholder"));
    toolbar.appendChild(searchInput);
    var searchButton = make("button", "btn btn-small btn-secondary", tr("scope.search"));
    searchButton.type = "button";
    toolbar.appendChild(searchButton);
    handle.body.appendChild(toolbar);

    var bulk = make("div", "scope-bulk");
    var pickCurrent = make(
      "button",
      "btn btn-small btn-secondary",
      tr("scope.pick_current")
    );
    var unpickCurrent = make(
      "button",
      "btn btn-small btn-secondary",
      tr("scope.unpick_current")
    );
    var invertCurrent = make(
      "button",
      "btn btn-small btn-secondary",
      tr("scope.invert_current")
    );
    var clearAll = make("button", "btn btn-small btn-secondary", tr("scope.clear_selected"));
    [pickCurrent, unpickCurrent, invertCurrent, clearAll].forEach(function (
      button
    ) {
      button.type = "button";
      bulk.appendChild(button);
    });
    handle.body.appendChild(bulk);

    var totalNote = make("p", "scope-tabs-note muted", "");
    handle.body.appendChild(totalNote);

    var listBox = make("div", "scope-column-list");
    handle.body.appendChild(listBox);

    var loadMore = make(
      "button",
      "btn btn-small btn-secondary scope-load-more",
      tr("scope.load_more")
    );
    loadMore.type = "button";
    loadMore.hidden = true;
    handle.body.appendChild(loadMore);

    var status = note("", "muted");
    handle.body.appendChild(status);

    var footerError = note("", "scope-note-warning");
    footerError.hidden = true;
    handle.foot.appendChild(footerError);

    addFootButton(handle, tr("scope.cancel"), "btn-secondary", handle.close);
    addFootButton(handle, tr("scope.apply"), "btn-primary", apply);

    function updateCounts() {
      handle.setCount(tr("scope.selected_columns", { n: picked.size }));
      var active = mode === "list";
      searchInput.disabled = !active;
      searchButton.disabled = !active;
      pickCurrent.disabled = !active || !view.list.length;
      unpickCurrent.disabled = !active || !view.list.length;
      invertCurrent.disabled = !active || !view.list.length;
      clearAll.disabled = !active || !picked.size;
    }

    function renderList() {
      listBox.textContent = "";
      if (view.error) {
        listBox.appendChild(note(view.error, "scope-note-warning"));
      }
      if (!view.list.length && !view.loading && !view.error) {
        listBox.appendChild(
          note(
            view.q ? tr("scope.no_matching_columns") : tr("scope.no_columns"),
            "muted"
          )
        );
      }
      view.list.forEach(function (item) {
        var name = String(item.column);
        var key = columnKey(name);
        var row = make("label", "scope-column-row");
        var checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "scope-column-checkbox";
        checkbox.checked = picked.has(key);
        checkbox.disabled = mode !== "list";
        checkbox.addEventListener("change", function () {
          if (checkbox.checked) {
            picked.set(key, name);
          } else {
            picked.delete(key);
          }
          row.classList.toggle("scope-column-selected", checkbox.checked);
          updateCounts();
        });
        row.appendChild(checkbox);
        row.appendChild(make("code", "", name));
        if (item.data_type) {
          row.appendChild(
            make("span", "scope-column-type muted", item.data_type)
          );
        }
        if (item.comment) {
          row.appendChild(
            make("span", "scope-column-comment muted", item.comment)
          );
        }
        if (item.sensitive) {
          row.appendChild(
            make(
              "span",
              "badge badge-warning",
              tr("scope.sensitive") +
                (item.sensitivity ? " · " + item.sensitivity : "")
            )
          );
        }
        if (checkbox.checked) {
          row.classList.add("scope-column-selected");
        }
        listBox.appendChild(row);
      });
      loadMore.hidden = !view.hasMore;
      totalNote.textContent = view.total
        ? view.list.length < view.total
          ? tr("scope.total_columns_loaded", {
              total: view.total,
              loaded: view.list.length,
            })
          : tr("scope.total_columns", { total: view.total })
        : "";
    }

    function fetchPage(reset, trigger) {
      if (!reset && view.loading) {
        return;
      }
      if (reset) {
        if (view.controller) {
          view.controller.abort();
        }
        view.offset = 0;
        view.list = [];
        view.error = "";
      }
      view.loading = true;
      status.textContent = tr("scope.loading");
      if (view.busyButton) {
        setBusy(view.busyButton, false);
        view.busyButton = null;
      }
      var busyButton =
        trigger === "more" ? loadMore : trigger === "search" ? searchButton : null;
      if (busyButton) {
        setBusy(busyButton, true);
        view.busyButton = busyButton;
      }
      var controller = window.AbortController ? new AbortController() : null;
      view.controller = controller;
      var params = new URLSearchParams();
      params.set("datasource_id", String(sourceId));
      params.set("database", entry.db);
      params.set("table", entry.table);
      params.set("offset", String(view.offset));
      params.set("limit", String(COLUMN_PAGE));
      if (view.q) {
        params.set("q", view.q);
      }
      requestJson("/admin/tokens/scope/columns?" + params.toString(), {
        signal: controller ? controller.signal : undefined,
      })
        .then(function (data) {
          view.total = Number(data.total) || 0;
          view.hasMore = Boolean(data.has_more);
          view.list = view.list.concat(
            Array.isArray(data.columns) ? data.columns : []
          );
          view.offset = view.list.length;
          view.error = "";
          status.textContent = "";
          renderList();
        })
        .catch(function (error) {
          if (error && error.name === "AbortError") {
            return;
          }
          view.error = tr("scope.load_failed", { error: error.message });
          status.textContent = "";
          renderList();
        })
        .then(function () {
          if (view.controller === controller) {
            view.controller = null;
            view.loading = false;
            if (busyButton && view.busyButton === busyButton) {
              setBusy(busyButton, false);
              view.busyButton = null;
            }
          }
        });
    }

    function setMode(next) {
      if (next === mode) {
        return;
      }
      mode = next;
      allRadio.checked = mode === "all";
      listRadio.checked = mode === "list";
      toolbar.hidden = mode !== "list";
      bulk.hidden = mode !== "list";
      footerError.hidden = true;
      renderList();
      updateCounts();
      if (mode === "list" && !view.list.length) {
        fetchPage(true);
      }
    }

    function apply() {
      if (mode === "list" && !picked.size) {
        footerError.textContent = tr("scope.require_one_column");
        footerError.hidden = false;
        return;
      }
      entry.columnsMode = mode;
      entry.columns = mode === "list" ? new Map(picked) : new Map();
      handle.close();
      onChange();
    }

    allRadio.addEventListener("change", function () {
      if (allRadio.checked) {
        setMode("all");
      }
    });
    listRadio.addEventListener("change", function () {
      if (listRadio.checked) {
        setMode("list");
      }
    });
    searchInput.addEventListener("input", function () {
      if (view.timer) {
        window.clearTimeout(view.timer);
      }
      view.timer = window.setTimeout(function () {
        view.timer = null;
        view.q = searchInput.value.trim();
        fetchPage(true);
      }, 300);
    });
    searchButton.addEventListener("click", function () {
      view.q = searchInput.value.trim();
      fetchPage(true, "search");
    });
    loadMore.addEventListener("click", function () {
      fetchPage(false, "more");
    });
    pickCurrent.addEventListener("click", function () {
      view.list.forEach(function (item) {
        picked.set(columnKey(item.column), String(item.column));
      });
      renderList();
      updateCounts();
    });
    unpickCurrent.addEventListener("click", function () {
      view.list.forEach(function (item) {
        picked.delete(columnKey(item.column));
      });
      renderList();
      updateCounts();
    });
    invertCurrent.addEventListener("click", function () {
      view.list.forEach(function (item) {
        var key = columnKey(item.column);
        if (picked.has(key)) {
          picked.delete(key);
        } else {
          picked.set(key, String(item.column));
        }
      });
      renderList();
      updateCounts();
    });
    clearAll.addEventListener("click", function () {
      if (!picked.size) {
        return;
      }
      if (
        !window.confirm(tr("scope.confirm_clear_columns", { n: picked.size }))
      ) {
        return;
      }
      picked.clear();
      renderList();
      updateCounts();
    });

    toolbar.hidden = mode !== "list";
    bulk.hidden = mode !== "list";
    fetchPage(true);
    updateCounts();
  }

  // ---------------------------------------------------------------- import

  function openImport(sourceId) {
    var meta = metaById.get(sourceId);
    if (!meta) {
      return;
    }
    var source = ensureSource(sourceId);
    if (!source.selected) {
      source.selected = true;
      render();
    }
    var originalTables = cloneTables(source.tables);
    var draft = null;
    var revision = 0;
    var handle = openDialog({
      title: tr("scope.import_title", { name: meta.name }),
      subtitle: tr("scope.import_subtitle", { limit: IMPORT_LIMIT }),
      variant: "modal",
      backdropClose: false,
    });

    var textarea = make("textarea", "scope-textarea");
    textarea.rows = 8;
    textarea.setAttribute("aria-label", tr("scope.import_title", { name: meta.name }));
    textarea.placeholder = tr("scope.import_placeholder", {
      lines:
        (meta.defaultDb ? meta.defaultDb + ".orders\n" : "shop.orders\n") +
        (meta.defaultDb
          ? meta.defaultDb + ".users.phone"
          : "shop.users.phone"),
    });
    handle.body.appendChild(textarea);

    var resultBox = make("div", "scope-import-result");
    handle.body.appendChild(resultBox);

    var status = note("", "muted");
    handle.body.appendChild(status);

    addFootButton(handle, tr("scope.cancel"), "btn-secondary", handle.close);
    var applyButton = addFootButton(
      handle,
      tr("scope.apply"),
      "btn-primary",
      commit
    );
    applyButton.disabled = true;

    function parseLines() {
      var lines = textarea.value.split(/\r?\n/);
      var items = [];
      var invalid = [];
      lines.forEach(function (rawLine, index) {
        var line = rawLine.trim();
        if (!line || line.charAt(0) === "#") {
          return;
        }
        var parts = line
          .split(/[.\t]/)
          .map(function (part) {
            return part.trim();
          })
          .filter(function (part) {
            return part.length > 0;
          });
        if (parts.length === 1) {
          parts = [meta.defaultDb, parts[0]];
        }
        if (parts.length < 2 || parts.length > 3 || !parts[0]) {
          invalid.push(index + 1);
          return;
        }
        items.push(parts);
      });
      return { items: items, invalid: invalid };
    }

    function validate() {
      var current = ++revision;
      draft = null;
      resultBox.textContent = "";
      status.textContent = "";
      var parsed = parseLines();
      if (parsed.invalid.length) {
        resultBox.appendChild(
          note(
            tr("scope.import_invalid_lines", {
              lines: parsed.invalid.slice(0, 10).join(tr("list_separator")),
            }),
            "scope-note-warning"
          )
        );
        applyButton.disabled = true;
        return;
      }
      if (!parsed.items.length) {
        resultBox.appendChild(note(tr("scope.import_empty"), "muted"));
        applyButton.disabled = true;
        return;
      }
      if (parsed.items.length > IMPORT_LIMIT) {
        resultBox.appendChild(
          note(
            tr("scope.import_too_many", { limit: IMPORT_LIMIT }),
            "scope-note-warning"
          )
        );
        applyButton.disabled = true;
        return;
      }
      status.textContent = tr("scope.import_validating", {
        n: parsed.items.length,
      });
      applyButton.disabled = true;
      setBusy(checkButton, true);
      requestJson("/admin/tokens/scope/resolve", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({ datasource_id: sourceId, items: parsed.items }),
      })
        .then(function (data) {
          if (current !== revision) return;
          var matched = Array.isArray(data.matched) ? data.matched : [];
          var missing = Array.isArray(data.missing) ? data.missing : [];
          draft = cloneTables(originalTables);
          matched.forEach(function (item) {
            var key = tableKey(item[0], item[1]);
            var entry = draft.get(key);
            if (!entry) {
              entry = newTableEntry(item[0], item[1]);
              draft.set(key, entry);
            }
            if (item.length === 3) {
              entry.columnsMode = "list";
              entry.columns.set(columnKey(item[2]), String(item[2]));
            }
          });
          status.textContent = "";
          resultBox.textContent = "";
          resultBox.appendChild(
            note(
              tr("scope.import_ok", { n: matched.length }),
              "scope-note-success"
            )
          );
          if (missing.length) {
            var box = make("div", "scope-import-missing");
            box.appendChild(
              make(
                "p",
                "scope-note-warning",
                tr("scope.import_missing", { n: missing.length })
              )
            );
            missing.slice(0, 50).forEach(function (item) {
              box.appendChild(
                make("code", "scope-import-missing-row", item.join("."))
              );
            });
            if (missing.length > 50) {
              box.appendChild(note(tr("scope.show_first_50"), "muted"));
            }
            resultBox.appendChild(box);
          }
          applyButton.disabled = matched.length === 0;
        })
        .catch(function (error) {
          if (current !== revision) return;
          status.textContent = "";
          resultBox.textContent = "";
          resultBox.appendChild(
            note(
              tr("scope.import_failed", { error: error.message }),
              "scope-note-warning"
            )
          );
          applyButton.disabled = true;
        })
        .finally(function () {
          if (current === revision) setBusy(checkButton, false);
        });
    }

    var checkButton = make(
      "button",
      "btn btn-small btn-secondary",
      tr("scope.verify")
    );
    checkButton.type = "button";
    checkButton.addEventListener("click", validate);
    handle.foot.insertBefore(checkButton, applyButton);

    textarea.addEventListener("input", function () {
      revision += 1;
      draft = null;
      setBusy(checkButton, false);
      resultBox.textContent = "";
      status.textContent = "";
      applyButton.disabled = true;
    });

    function commit() {
      if (!draft || !draft.size || applyButton.disabled) {
        return;
      }
      if (
        (source.tableMode === "all" || source.unrestrictedDatabases.size) &&
        !window.confirm(tr("scope.confirm_import_narrow", { n: draft.size }))
      ) {
        return;
      }
      source.tableMode = "list";
      source.unrestrictedDatabases = new Set();
      source.tables = cloneTables(draft);
      handle.close();
      render();
    }
  }

  return {openTablePicker, openImport};
}

export { createPickers };
