(function () {
  "use strict";

  var token = document.getElementById("credential-token");
  var datasource = document.getElementById("credential-datasource");

  var database = document.getElementById("credential-database");
  var status = document.getElementById("credential-options-status");
  var empty = status.textContent;
  var submit = token.form.querySelector('button[type="submit"]');
  var revision = 0;

  async function reload() {
    var current = ++revision;
    var params = new URLSearchParams({token_id: token.value, datasource_id: datasource.value});
    submit.disabled = database.disabled = true;
    status.hidden = false;
    status.textContent = window.tr("db_loading");
    try {
      var response = await fetch("/admin/credentials/options?" + params.toString());
      var options = await response.json().catch(function () {
        return null;
      });
      if (!response.ok) {
        throw new Error(
          (options && options.error && options.error.message) || ""
        );
      }
      if (current !== revision) return;
      datasource.replaceChildren(...options.datasources.map(function (ds) {
        return new Option(ds.name, ds.id, false, ds.id === options.datasource_id);
      }));
      database.replaceChildren(...options.databases.map(function (name) {
        return new Option(name, name, false, name === options.database);
      }));
      status.textContent = empty;
      status.hidden = Boolean(database.value);
      submit.disabled = database.disabled = !database.value;
    } catch (error) {
      if (current !== revision) return;
      database.replaceChildren();
      status.textContent =
        (error && error.message) || window.tr("db_load_failed_short");
    }
  }

  token.addEventListener("change", reload);
  datasource.addEventListener("change", reload);

  var kind = document.getElementById("credential-kind");

  function syncKindFields() {
    var isLong = kind && kind.value === "long";
    document.querySelectorAll('[data-kind-field="long"]').forEach(function (field) {
      field.hidden = !isLong;
    });
    document.querySelectorAll('[data-kind-field="short"]').forEach(function (field) {
      field.hidden = isLong;
    });
    document.querySelectorAll("[data-long-required]").forEach(function (field) {
      field.disabled = !isLong;
      field.required = isLong;
    });
  }

  if (kind) {
    kind.addEventListener("change", syncKindFields);
  }
  syncKindFields();
})();
