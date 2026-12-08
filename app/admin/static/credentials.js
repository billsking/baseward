(function () {
  "use strict";

  var token = document.getElementById("credential-token");
  var datasource = document.getElementById("credential-datasource");

  function reload() {
    var params = new URLSearchParams();
    if (token && token.value) {
      params.set("token_id", token.value);
    }
    if (datasource && datasource.value) {
      params.set("datasource_id", datasource.value);
    }
    window.location.assign("/admin/credentials/new?" + params.toString());
  }

  if (token) {
    token.addEventListener("change", reload);
  }
  if (datasource) {
    datasource.addEventListener("change", reload);
  }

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
      field.required = isLong;
    });
  }

  if (kind) {
    kind.addEventListener("change", syncKindFields);
  }
  syncKindFields();
})();