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


  // Keep the admin password reset form floating beside its trigger instead of
  // expanding the table row or being clipped by the horizontal scroll wrapper.
  document.querySelectorAll("details.admin-password-reset").forEach(function (details) {
    var summary = details.querySelector("summary");
    var form = details.querySelector("form");
    if (!summary || !form) {
      return;
    }
    function place() {
      if (!details.open) {
        return;
      }
      var rect = summary.getBoundingClientRect();
      var width = Math.min(280, window.innerWidth - 16);
      var left = Math.min(Math.max(8, rect.right - width), window.innerWidth - width - 8);
      var height = Math.min(form.scrollHeight || 240, window.innerHeight - 16);
      var top = rect.bottom + 6;
      if (top + height > window.innerHeight - 8) {
        top = Math.max(8, rect.top - height - 6);
      }
      form.style.width = width + "px";
      form.style.left = left + "px";
      form.style.top = top + "px";
    }
    details.addEventListener("toggle", place);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    document.addEventListener("click", function (event) {
      if (details.open && !details.contains(event.target)) {
        details.open = false;
      }
    });
  });

  // Mobile navigation uses a native checkbox so it also works without JavaScript.
  // Enhance it with Escape-to-close and cleanup after navigation or resize.
  var navToggle = document.getElementById("nav-toggle");
  if (navToggle) {
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && navToggle.checked) {
        navToggle.checked = false;
        navToggle.focus();
      }
    });
    document.querySelectorAll(".nav a").forEach(function (link) {
      link.addEventListener("click", function () {
        navToggle.checked = false;
      });
    });
    var desktopQuery = window.matchMedia("(min-width: 1025px)");
    var resetOnDesktop = function (event) {
      if (event.matches) {
        navToggle.checked = false;
      }
    };
    if (desktopQuery.addEventListener) {
      desktopQuery.addEventListener("change", resetOnDesktop);
    }
  }

  // Forms that require ticking a confirmation box before the submit button unlocks
  // (for example, turning a database writable).
  document.querySelectorAll("form[data-confirm-check]").forEach(function (form) {
    var box = form.querySelector('input[type="checkbox"][name="confirm"]');
    var button = form.querySelector('button[type="submit"]');
    if (!box || !button) {
      return;
    }
    function sync() {
      if (button.getAttribute("data-busy") === "1") {
        return;
      }
      button.disabled = !box.checked;
    }
    box.addEventListener("change", sync);
    sync();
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

  function copySourceText(target) {
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) {
      return (target.value || "").trim();
    }
    return (target.textContent || "").trim();
  }

  document.querySelectorAll("[data-copy-target]").forEach(function (button) {
    button.addEventListener("click", function () {
      var target = document.getElementById(button.getAttribute("data-copy-target"));
      if (!target) {
        return;
      }
      var text = copySourceText(target);
      copyText(text).then(
        function () {
          if (!button.hasAttribute("data-copy-label")) {
            button.setAttribute("data-copy-label", button.textContent);
          }
          var original = button.getAttribute("data-copy-label");
          if (button._copyTimer) {
            window.clearTimeout(button._copyTimer);
          }
          button.textContent = window.tr("copy_done");
          button._copyTimer = window.setTimeout(function () {
            button.textContent = original;
            button._copyTimer = null;
          }, 1500);
        },
        function () {
          window.prompt(window.tr("copy_failed"), text);
        }
      );
    });
  });

  document.querySelectorAll("[data-download-target]").forEach(function (button) {
    button.addEventListener("click", function () {
      var target = document.getElementById(button.getAttribute("data-download-target"));
      if (!target) {
        return;
      }
      var blob = new Blob([copySourceText(target) + "\n"], {
        type: "text/plain;charset=utf-8",
      });
      var url = URL.createObjectURL(blob);
      var link = document.createElement("a");
      link.href = url;
      link.download = button.getAttribute("data-download-name") || "download.txt";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.setTimeout(function () {
        URL.revokeObjectURL(url);
      }, 1000);
    });
  });
})();
