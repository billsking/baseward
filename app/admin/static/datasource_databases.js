(function () {
  var root = document.querySelector("[data-db-picker]");
  if (!root) return;
  var form = root.closest("form");
  var mode = root.getAttribute("data-mode");
  var refreshUrl = root.getAttribute("data-refresh-url");
  var csrf = root.getAttribute("data-csrf");
  var options = root.querySelector("[data-db-options]");
  var filter = root.querySelector("[data-db-filter]");
  var status = root.querySelector("[data-db-status]");
  var view = root.querySelector("[data-db-view]");
  var count = root.querySelector("[data-db-count]");
  var rowTemplate = root.querySelector("[data-db-row]");
  var payload = root.querySelector('[name="database_remarks"]');
  var drafts = new Map(Object.entries(JSON.parse(payload.value)));
  var paste = root.querySelector("[data-db-paste]");
  var changes = root.querySelector("[data-db-changes]");
  var resultText = root.querySelector("[data-db-result]");
  var apply = root.querySelector("[data-db-apply]");
  var pending = new Map();
  var refreshButton = root.querySelector("[data-db-refresh]");
  var defaultSelect = form ? form.querySelector("[data-db-default]") : null;
  var submitButton = form ? form.querySelector('button[type="submit"]') : null;

  function boxes() {
    return Array.prototype.slice.call(
      options.querySelectorAll('input[type="checkbox"][name="databases"]')
    );
  }

  function checkedNames() {
    return boxes()
      .filter(function (box) {
        return box.checked;
      })
      .map(function (box) {
        return box.value;
      });
  }

  function setStatus(text, isError) {
    status.textContent = text;
    status.classList.toggle("error-text", Boolean(isError));
  }

  function rebuildDefault(preferred) {
    if (!defaultSelect) return;
    var names = checkedNames();
    var previous = preferred || defaultSelect.value;
    defaultSelect.replaceChildren();
    if (!names.length) {
      var empty = document.createElement("option");
      empty.value = "";
      empty.textContent = window.tr("db_placeholder");
      defaultSelect.appendChild(empty);
      return;
    }
    names.forEach(function (name) {
      var option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      defaultSelect.appendChild(option);
    });
    defaultSelect.value = names.indexOf(previous) >= 0 ? previous : names[0];
  }

  function render(names, checkedSet, unavailable) {
    options.replaceChildren();
    var selected = new Set(checkedSet);
    names.forEach(function (name) {
      var row = rowTemplate.content.firstElementChild.cloneNode(true);
      var box = row.querySelector('[name="databases"]');
      box.value = name;
      box.checked = selected.has(name);
      row.querySelector(".mono").textContent = name;
      if (unavailable.has(name)) {
        var warning = document.createElement("small");
        warning.className = "error-text";
        warning.textContent = window.tr("db_unavailable");
        row.querySelector("label").appendChild(warning);
      }
      var input = row.querySelector("[data-db-remark]");
      input.value = drafts.get(name) || "";
      input.setAttribute("aria-label", name + " · " + input.placeholder);
      options.appendChild(row);
    });
  }

  // HTML maxlength counts UTF-16 code units. Match the server's Unicode character count.
  function validRemark(value) {
    return !/[\x00\r\n\t]/.test(value) && Array.from(value).length <= 256;
  }

  function updateRows() {
    var term = filter.value.trim().toLowerCase();
    var selected = Object.create(null);
    var noted = 0;
    var visible = 0;
    var all = boxes();
    all.forEach(function (box) {
      var row = box.closest(".db-option");
      var input = row.querySelector("[data-db-remark]");
      var remark = input.value.trim();
      drafts.set(box.value, input.value);
      input.disabled = !box.checked;
      var invalid = box.checked && !validRemark(remark);
      input.setCustomValidity(invalid ? window.tr("db_bad_row") : "");
      row.querySelector("[data-db-erase]").disabled = !box.checked || !input.value;
      if (box.checked) {
        selected[box.value] = remark;
        if (remark) noted++;
      }
      var matches = box.value.toLowerCase().includes(term) || remark.toLowerCase().includes(term);
      // Keep the focused editor visible until the user finishes typing.
      row.hidden = !invalid && document.activeElement !== input && (!matches ||
        (view.value !== "all" && !box.checked) ||
        (view.value === "missing" && Boolean(remark)) ||
        (view.value === "noted" && !remark));
      if (!row.hidden) visible++;
    });
    var n = Object.keys(selected).length;
    count.textContent = window.tr("db_count", {
      visible: visible, total: all.length, selected: n, noted: noted, missing: n - noted
    });
    payload.value = JSON.stringify(selected);
    payload.disabled = false;
  }

  function invalidatePreview() {
    pending.clear();
    changes.replaceChildren();
    resultText.textContent = "";
    apply.disabled = true;
  }

  function selectionChanged() {
    invalidatePreview();
    updateRows();
    rebuildDefault();
  }

  paste.addEventListener("input", invalidatePreview);
  root.querySelector("[data-db-preview]").addEventListener("click", function () {
    invalidatePreview();
    var selected = new Set(checkedNames());
    var lines = paste.value.split(/\r?\n/).filter(function (line) { return line.trim(); });
    var names = new Set();
    var repeated = new Set();
    var rows = lines.map(function (line) {
      var cells = line.split("\t");
      var name = cells[0].trim();
      if (names.has(name)) repeated.add(name);
      names.add(name);
      return { name: name, remark: cells.length === 2 ? cells[1].trim() : null };
    });
    rows.forEach(function (row) {
      var item = document.createElement("li");
      var reason;
      if (!row.name || row.remark === null || !validRemark(row.remark)) {
        reason = window.tr("db_bad_row");
      } else if (repeated.has(row.name)) {
        reason = window.tr("db_duplicate_row");
      } else if (!selected.has(row.name)) {
        reason = window.tr("db_not_selected");
      } else {
        pending.set(row.name, row.remark);
      }
      item.classList.toggle("error-text", Boolean(reason));
      item.textContent = row.name + ": " + (reason || ((drafts.get(row.name) || "—") +
        " → " + (row.remark || window.tr("db_erase"))));
      changes.appendChild(item);
    });
    resultText.textContent = window.tr("db_preview_count", { n: pending.size, skipped: rows.length - pending.size });
    apply.disabled = !pending.size;
  });

  apply.addEventListener("click", function () {
    var n = pending.size;
    boxes().forEach(function (box) {
      if (box.checked && pending.has(box.value)) {
        box.closest(".db-option").querySelector("[data-db-remark]").value = pending.get(box.value);
      }
    });
    invalidatePreview();
    updateRows();
    resultText.textContent = window.tr("db_applied", { n: n });
  });

  function fail(message) {
    setStatus(message, true);
    if (refreshButton) {
      window.setButtonBusy(refreshButton, false);
    }
    if (mode === "new" && submitButton) {
      submitButton.disabled = true;
    }
  }

  function refresh() {
    var data = new FormData();
    data.append("_csrf", csrf);
    var fields = ["host", "port", "username", "password", "tls_mode", "tls_ca"];
    if (mode === "new") {
      fields.push("default_database");
    }
    fields.forEach(function (name) {
      var field = form.querySelector('[name="' + name + '"]');
      data.append(name, field ? field.value : "");
    });
    var wasDisabled = submitButton && submitButton.disabled;
    if (submitButton) submitButton.disabled = true;
    setStatus(window.tr("db_loading"), false);
    if (refreshButton) {
      window.setButtonBusy(refreshButton, true);
    }
    fetch(refreshUrl, { method: "POST", body: data, credentials: "same-origin" })
      .then(function (response) {
        return response.json().then(function (body) {
          return { ok: response.ok, body: body };
        });
      })
      .then(function (result) {
        if (fields.some(function (name) {
          var field = form.querySelector('[name="' + name + '"]');
          return (field ? field.value : "") !== data.get(name);
        })) {
          if (submitButton) submitButton.disabled = wasDisabled;
          fail(window.tr("db_refresh_changed"));
          return;
        }
        if (!result.ok) {
          var error = result.body && result.body.error;
          if (submitButton) submitButton.disabled = wasDisabled;
          fail((error && error.message) || window.tr("db_load_failed_short"));
          return;
        }
        var names = result.body && result.body.databases;
        if (!Array.isArray(names) || names.some(function (name) { return typeof name !== "string"; })) {
          throw new Error("Invalid database list");
        }
        var previous = checkedNames();
        if (mode === "new" && !previous.length) {
          var initial = defaultSelect ? defaultSelect.value : "";
          if (names.indexOf(initial) < 0) {
            var field = form.querySelector('[name="default_database"]');
            initial = field ? field.value : "";
          }
          previous = names.indexOf(initial) >= 0 ? [initial] : names.slice(0, 1);
        }
        // A partial upstream list must not silently remove saved grants or drafts.
        var upstream = new Set(names);
        var unavailable = new Set(mode === "edit" ? previous.filter(function (name) {
          return !upstream.has(name);
        }) : []);
        render(names.concat(Array.from(unavailable)), previous, unavailable);
        selectionChanged();
        var message = window.tr("db_loaded", { n: names.length });
        if (unavailable.size) message += " · " + window.tr("db_retained", { n: unavailable.size });
        setStatus(message, unavailable.size > 0);
        if (refreshButton) {
          window.setButtonBusy(refreshButton, false);
        }
        if (submitButton) submitButton.disabled = false;
      })
      .catch(function () {
        if (submitButton) submitButton.disabled = wasDisabled;
        fail(window.tr("db_load_failed"));
      });
  }

  if (refreshButton) {
    refreshButton.addEventListener("click", refresh);
  }

  filter.addEventListener("input", updateRows);
  view.addEventListener("change", updateRows);
  function selectVisible(checked) {
    boxes().forEach(function (box) {
      if (!box.closest(".db-option").hidden) box.checked = checked;
    });
    selectionChanged();
  }
  root.querySelector("[data-db-all]").addEventListener("click", function () { selectVisible(true); });
  root.querySelector("[data-db-clear]").addEventListener("click", function () { selectVisible(false); });
  options.addEventListener("change", function (event) {
    if (event.target.name === "databases") selectionChanged();
  });
  options.addEventListener("input", function (event) {
    if (!event.target.matches("[data-db-remark]")) return;
    invalidatePreview();
    updateRows();
  });
  options.addEventListener("focusout", function (event) {
    if (!event.target.closest(".db-option").contains(event.relatedTarget)) updateRows();
  });
  options.addEventListener("click", function (event) {
    if (!event.target.matches("[data-db-erase]")) return;
    event.target.closest(".db-option").querySelector("[data-db-remark]").value = "";
    invalidatePreview();
    updateRows();
  });

  if (form) {
    form.addEventListener("submit", function (event) {
      if (!checkedNames().length) {
        event.preventDefault();
        setStatus(window.tr("db_select_first"), true);
        return;
      }
      if (defaultSelect && !defaultSelect.value) {
        event.preventDefault();
        setStatus(window.tr("db_default_required"), true);
      }
    });
  }

  if (mode === "new" && submitButton && !boxes().length) {
    submitButton.disabled = true;
  }
  selectionChanged();
})();
