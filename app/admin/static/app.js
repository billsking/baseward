(function () {
  "use strict";

  window.tr = function (key, params) {
    var catalog = window.ADMIN_I18N || {};
    var text = catalog[key] || key;
    if (!params) {
      return text;
    }
    return text.replace(/\{(\w+)\}/g, function (match, name) {
      return Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match;
    });
  };

  function setButtonBusy(button, busy) {
    if (!button) {
      return;
    }
    if (busy) {
      if (button.getAttribute("data-busy") === "1") {
        return;
      }
      button.setAttribute("data-busy", "1");
      button.classList.add("is-loading");
      button.setAttribute("aria-busy", "true");
      button.setAttribute("data-prev-disabled", button.disabled ? "1" : "0");
      button.disabled = true;
    } else {
      if (button.getAttribute("data-busy") !== "1") {
        return;
      }
      button.removeAttribute("data-busy");
      button.classList.remove("is-loading");
      button.removeAttribute("aria-busy");
      button.disabled = button.getAttribute("data-prev-disabled") === "1";
      button.removeAttribute("data-prev-disabled");
    }
  }
  window.setButtonBusy = setButtonBusy;

  // Runs last in the submit bubble, so every page script has already had its
  // chance to block the submit (validation, confirm dialogs).
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.tagName !== "FORM" || event.defaultPrevented) {
      return;
    }
    if (form.getAttribute("data-submitting") === "1") {
      event.preventDefault();
      return;
    }
    form.setAttribute("data-submitting", "1");
    form
      .querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]')
      .forEach(function (button) {
        setButtonBusy(button, true);
      });
  });

  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) {
      return;
    }
    document.querySelectorAll(".is-loading").forEach(function (button) {
      setButtonBusy(button, false);
    });
    document.querySelectorAll('form[data-submitting="1"]').forEach(function (form) {
      form.removeAttribute("data-submitting");
    });
  });

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var message = form.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
      }
    });
  });

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      try {
        var ok = document.execCommand("copy");
        document.body.removeChild(area);
        ok ? resolve() : reject(new Error("copy failed"));
      } catch (error) {
        document.body.removeChild(area);
        reject(error);
      }
    });
  }

  document.querySelectorAll("[data-copy-target]").forEach(function (button) {
    button.addEventListener("click", function () {
      var target = document.getElementById(button.getAttribute("data-copy-target"));
      if (!target) {
        return;
      }
      copyText(target.textContent.trim()).then(
        function () {
          var original = button.textContent;
          button.textContent = window.tr("copy_done");
          window.setTimeout(function () {
            button.textContent = original;
          }, 1500);
        },
        function () {
          window.prompt(window.tr("copy_failed"), target.textContent.trim());
        }
      );
    });
  });
})();
