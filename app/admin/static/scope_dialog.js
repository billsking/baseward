const tr = window.tr;
let dialogDepth = 0;
let dialogSeq = 0;

function setBusy(button, busy) {
  if (button && window.setButtonBusy) {
    window.setButtonBusy(button, busy);
  }
}

function make(tag, className, text) {
  var element = document.createElement(tag);
  if (className) {
    element.className = className;
  }
  if (text !== undefined && text !== null) {
    element.textContent = String(text);
  }
  return element;
}

function note(text, className) {
  return make("p", "scope-note " + (className || ""), text);
}

function pushDialog() {
  dialogDepth += 1;
  document.body.classList.add("scope-dialog-open");
}

function popDialog() {
  dialogDepth = Math.max(0, dialogDepth - 1);
  if (!dialogDepth) {
    document.body.classList.remove("scope-dialog-open");
  }
}

function trapFocus(event, container) {
  var nodes = container.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  );
  var list = Array.prototype.filter.call(nodes, function (element) {
    return element.offsetParent !== null;
  });
  if (!list.length) {
    return;
  }
  var first = list[0];
  var last = list[list.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function openDialog(options) {
  var overlay = make("div", "scope-overlay");
  var dialog = make(
    "div",
    "scope-dialog " +
      (options.variant === "modal" ? "scope-modal" : "scope-drawer")
  );
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialogSeq += 1;
  var titleId = "scope-dialog-title-" + dialogSeq;
  dialog.setAttribute("aria-labelledby", titleId);

  var head = make("div", "scope-dialog-head");
  var titleBox = make("div", "scope-dialog-title");
  var titleNode = make("h4", "", options.title);
  titleNode.id = titleId;
  titleBox.appendChild(titleNode);
  if (options.subtitle) {
    titleBox.appendChild(make("p", "muted", options.subtitle));
  }
  var count = make("span", "scope-dialog-count", options.count || "");
  var closeButton = make("button", "btn btn-small btn-ghost", tr("scope.close"));
  closeButton.type = "button";
  head.appendChild(titleBox);
  head.appendChild(count);
  head.appendChild(closeButton);

  var body = make("div", "scope-dialog-body");
  var foot = make("div", "scope-dialog-foot");
  dialog.appendChild(head);
  dialog.appendChild(body);
  dialog.appendChild(foot);
  overlay.appendChild(dialog);
  document.body.appendChild(overlay);
  pushDialog();

  var previousFocus = document.activeElement;
  var closed = false;

  function onKey(event) {
    if (event.key === "Escape") {
      event.stopPropagation();
      close();
    } else if (event.key === "Tab") {
      trapFocus(event, dialog);
    }
  }

  function close() {
    if (closed) {
      return;
    }
    closed = true;
    document.removeEventListener("keydown", onKey);
    if (overlay.parentNode) {
      overlay.parentNode.removeChild(overlay);
    }
    popDialog();
    if (previousFocus && previousFocus.focus) {
      previousFocus.focus();
    }
    if (options.onClose) {
      options.onClose();
    }
  }

  document.addEventListener("keydown", onKey);
  closeButton.addEventListener("click", close);
  if (options.backdropClose !== false) {
    overlay.addEventListener("mousedown", function (event) {
      if (event.target === overlay) {
        close();
      }
    });
  }

  var focusTarget = dialog.querySelector(
    "input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button"
  );
  if (focusTarget) {
    focusTarget.focus();
  }

  return {
    overlay: overlay,
    dialog: dialog,
    body: body,
    foot: foot,
    close: close,
    setCount: function (text) {
      count.textContent = text || "";
    },
  };
}

function addFootButton(handle, label, className, onClick) {
  var button = make("button", "btn " + className, label);
  button.type = "button";
  button.addEventListener("click", onClick);
  handle.foot.appendChild(button);
  return button;
}

export { make, note, setBusy, openDialog, addFootButton };
