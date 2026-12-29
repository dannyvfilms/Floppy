function trackModalDispatchInputEvents(input) {
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}
window.trackModalDispatchInputEvents = trackModalDispatchInputEvents;

function trackModalParseProgressMinutes(value) {
  if (!value) {
    return null;
  }

  const normalizedValue = value.trim().toLowerCase();
  if (!normalizedValue) {
    return null;
  }

  if (/^\d+(?:\.\d+)?$/.test(normalizedValue)) {
    const convertedValue = Number.parseFloat(normalizedValue);
    return Number.isFinite(convertedValue) && convertedValue >= 0
      ? Math.trunc(convertedValue * 60)
      : null;
  }

  if (normalizedValue.includes(":")) {
    const chunks = normalizedValue.split(":");
    if (chunks.length !== 2) {
      return null;
    }

    const [hoursString, minutesString] = chunks;
    if (!/^\d+$/.test(hoursString) || !/^\d+$/.test(minutesString)) {
      return null;
    }

    const minutes = Number.parseInt(minutesString, 10);
    if (minutes < 0 || minutes > 59) {
      return null;
    }

    return Number.parseInt(hoursString, 10) * 60 + minutes;
  }

  const unitPattern = /(\d+(?:\.\d+)?)\s*(hours?|hrs?|hr|h|minutes?|mins?|min|m)/g;
  const matches = [...normalizedValue.matchAll(unitPattern)];
  if (!matches.length) {
    return null;
  }

  if (normalizedValue.replace(unitPattern, "").trim()) {
    return null;
  }

  let totalMinutes = 0;
  for (const match of matches) {
    const amount = Number.parseFloat(match[1]);
    if (!Number.isFinite(amount)) {
      return null;
    }

    const unit = match[2];
    if (unit.startsWith("h") || unit.startsWith("hr")) {
      totalMinutes += amount * 60;
    } else {
      totalMinutes += amount;
    }
  }

  return Math.trunc(totalMinutes);
}

function trackModalClearAutoFilledField(form, fieldName) {
  if (!form || !window.Alpine) {
    return;
  }

  try {
    const data = Alpine.$data(form);
    if (data?.autoFilled && fieldName in data.autoFilled) {
      data.autoFilled[fieldName] = false;
    }
  } catch {
    // Ignore Alpine lookup failures and still update the DOM field value.
  }
}
window.trackModalClearAutoFilledField = trackModalClearAutoFilledField;

// The user chose "no end date" (the clear button or None): stop defaulting it.
function trackModalMarkEndCleared(form) {
  if (!form || !window.Alpine) {
    return;
  }

  try {
    const data = Alpine.$data(form);
    if (data && "endCleared" in data) {
      data.endCleared = true;
    }
  } catch {
    // Ignore Alpine lookup failures; the end date just keeps its default.
  }
}
window.trackModalMarkEndCleared = trackModalMarkEndCleared;

function trackModalFormatLocalDateTime(date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  const hours = String(date.getHours()).padStart(2, "0");
  const minutes = String(date.getMinutes()).padStart(2, "0");

  return `${year}-${month}-${day}T${hours}:${minutes}`;
}

function trackModalParseLocalDateTime(value) {
  if (!value || !value.includes("T")) {
    return null;
  }

  const [datePart, timePart] = value.split("T");
  const [year, month, day] = datePart.split("-").map(Number);
  const [hours, minutes] = timePart.split(":").map(Number);

  if ([year, month, day, hours, minutes].some(Number.isNaN)) {
    return null;
  }

  return new Date(year, month - 1, day, hours, minutes, 0, 0);
}

function trackModalResolveElement(target) {
  if (typeof target === "string") {
    return document.getElementById(target);
  }

  if (target instanceof Element) {
    return target;
  }

  return null;
}

function trackModalGetStateKeyFromExpression(expression) {
  if (!expression) {
    return null;
  }

  if (expression.includes("createTrackOpen")) {
    return "createTrackOpen";
  }
  if (expression.includes("editTrackOpen")) {
    return "editTrackOpen";
  }
  if (expression.includes("trackOpen")) {
    return "trackOpen";
  }
  if (expression.includes("historyOpen")) {
    return "historyOpen";
  }

  return null;
}

// A modal teleported to <body> is no longer a DOM descendant of the element
// that owns its Alpine state; Alpine records the way back on the teleported root.
function trackModalParent(node) {
  return (node._x_teleportBack || node).parentElement;
}

function trackModalFindStateTarget(target) {
  const element = trackModalResolveElement(target);
  if (!element || !window.Alpine) {
    return null;
  }

  let node = element;
  while (node) {
    if (node.hasAttribute?.("x-show")) {
      const stateKey = trackModalGetStateKeyFromExpression(
        node.getAttribute("x-show"),
      );
      if (stateKey) {
        let host = node;
        while (host && !host.hasAttribute?.("x-data")) {
          host = trackModalParent(host);
        }
        if (host) {
          return { host, stateKey };
        }
      }
    }
    node = trackModalParent(node);
  }

  node = element;
  while (node) {
    if (node.hasAttribute?.("x-data")) {
      try {
        const data = Alpine.$data(node);
        if (data) {
          if (Object.prototype.hasOwnProperty.call(data, "createTrackOpen")) {
            return { host: node, stateKey: "createTrackOpen" };
          }
          if (Object.prototype.hasOwnProperty.call(data, "editTrackOpen")) {
            return { host: node, stateKey: "editTrackOpen" };
          }
          if (Object.prototype.hasOwnProperty.call(data, "trackOpen")) {
            return { host: node, stateKey: "trackOpen" };
          }
          if (Object.prototype.hasOwnProperty.call(data, "historyOpen")) {
            return { host: node, stateKey: "historyOpen" };
          }
        }
      } catch {
        // Ignore Alpine lookup failures and keep searching.
      }
    }
    node = trackModalParent(node);
  }

  return null;
}

function trackModalSetOpen(target, isOpen) {
  const stateTarget = trackModalFindStateTarget(target);
  if (!stateTarget || !window.Alpine) {
    return false;
  }

  try {
    const data = Alpine.$data(stateTarget.host);
    if (!data || !(stateTarget.stateKey in data)) {
      return false;
    }
    data[stateTarget.stateKey] = isOpen;
    return true;
  } catch {
    return false;
  }
}

function trackModalOpenWhenReady(formId, attempt = 0) {
  const form = document.getElementById(formId);
  if (form && trackModalSetOpen(form, true)) {
    return true;
  }

  if (attempt >= 10) {
    return false;
  }

  window.setTimeout(() => {
    trackModalOpenWhenReady(formId, attempt + 1);
  }, 25);

  return false;
}

function trackModalCloseAll() {
  document.querySelectorAll("[x-show]").forEach((node) => {
    if (node.querySelector("[data-track-modal-root]")) {
      trackModalSetOpen(node, false);
    }
  });
}

function trackModalToastOutlet() {
  const outlet = document.getElementById("htmx-toast-outlet");
  return outlet?.firstElementChild || outlet;
}

function trackModalCreateToast(detail) {
  const message = (detail && detail.message) || "";
  if (!message) {
    return null;
  }

  const type = (detail && detail.type) || "info";
  const toast = document.createElement("div");
  toast.className = `flex items-center gap-2 rounded-md border px-3 py-2 shadow-lg text-white toast-${type} opacity-0`;
  toast.setAttribute("role", type === "error" ? "alert" : "status");
  toast.innerHTML = `
    <p class="text-sm font-medium flex-1"></p>
    <button type="button"
            class="text-current opacity-70 hover:opacity-100 transition-opacity cursor-pointer"
            aria-label="">x</button>
  `;
  toast.querySelector("button").setAttribute("aria-label", gettext("Dismiss notification"));
  toast.querySelector("p").textContent = message;
  // Optional link ({label, href}) beside the message, e.g. "See what's new".
  const action = detail && detail.action;
  if (action && action.href && action.label) {
    const link = document.createElement("a");
    link.href = action.href;
    link.className = "text-sm font-medium underline whitespace-nowrap";
    link.textContent = action.label;
    link.addEventListener("click", () => toast.remove());
    toast.querySelector("button").before(link);
  }
  toast
    .querySelector("button")
    .addEventListener("click", () => toast.remove());

  toast.classList.add(
    "transition-all",
    "duration-300",
    "ease-out",
    "transform",
    "translate-y-[-1rem]",
  );
  window.setTimeout(() => {
    toast.classList.add("opacity-100", "transform-none");
  }, 10);

  const duration = Number.parseInt(detail.duration, 10);
  const timeout = Number.isFinite(duration)
    ? duration
    : type === "warning" || type === "error"
      ? 8000
      : 5000;
  window.setTimeout(() => toast.remove(), timeout);
  return toast;
}

window.closeTrackModal = function closeTrackModal(target) {
  return trackModalSetOpen(target, false);
};

// Lets the shared Track dialog mirror the Alpine open flag when its host was
// swapped into a card (episode tracking) and has no legacy modal root to watch.
window.watchTrackModalOpen = function watchTrackModalOpen(target, callback) {
  const stateTarget = trackModalFindStateTarget(target);
  if (!stateTarget || !window.Alpine) {
    return null;
  }

  try {
    const data = Alpine.$data(stateTarget.host);
    const runner = Alpine.effect(() => {
      callback(Boolean(data[stateTarget.stateKey]));
    });
    return () => {
      try {
        Alpine.release(runner);
      } catch {
        // The effect is already gone with its component.
      }
    };
  } catch {
    return null;
  }
};

window.openTrackModal = function openTrackModal(target) {
  return trackModalSetOpen(target, true);
};

window.showTrackToast = function showTrackToast(detail) {
  const outlet = trackModalToastOutlet();
  const toast = trackModalCreateToast(detail || {});
  if (!outlet || !toast) {
    return false;
  }

  outlet.appendChild(toast);
  return true;
};

function trackModalHandleClose(event) {
  const requestElement = event.detail?.elt;
  const operationField = requestElement?.querySelector?.(
    '[name="watch_operation_id"]',
  );
  if (operationField && event.detail?.watchOperationId) {
    operationField.value = event.detail.watchOperationId;
  }

  const formId = event.detail?.formId;
  if (formId) {
    const form = document.getElementById(formId);
    if (form) {
      trackModalSetOpen(form, false);
    }
    return;
  }

  trackModalCloseAll();
}

function trackModalHandleOpen(event) {
  const formId = event.detail?.formId;
  if (!formId) {
    return;
  }

  trackModalOpenWhenReady(formId);
}

// Opening a tracker always fetches a fresh form. Drop the previous copy when that request goes out: left in
// place it is shown first, and then replaced under whatever the person had already changed in it.
function trackModalDropStaleForm(event) {
  const target = event.detail?.target;
  const previous = target?.querySelector?.(":scope > [data-track-popup], :scope > [data-track-modal-root]");
  if (event.detail?.requestConfig?.verb !== "get" || !previous) {
    return;
  }
  window.htmx.swap(target, "", { swapStyle: "innerHTML", swapDelay: 0, settleDelay: 0 });
}

function trackModalHandleToast(event) {
  window.showTrackToast(event.detail || {});
}

// A request that never reached the server otherwise fails with no message.
function trackModalHandleConnectionLost() {
  const message = gettext("Connection to the server lost. Check your connection and try again.");
  const outlet = trackModalToastOutlet();
  // Pages that poll fail again every few seconds: show one toast at a time.
  const shown = Array.from(outlet ? outlet.querySelectorAll("p") : [])
    .some((text) => text.textContent === message);
  if (!shown) {
    window.showTrackToast({ message, type: "error" });
  }
}

// Bind once: this script is re-evaluated on boosted (hx-boost) navigation.
if (!window.__floppyMediaStatusDateHandlerBound) {
  window.__floppyMediaStatusDateHandlerBound = true;
  document.addEventListener("closeModal", trackModalHandleClose);
  document.addEventListener("openModal", trackModalHandleOpen);
  document.addEventListener("showToast", trackModalHandleToast);
  document.addEventListener("htmx:beforeSend", trackModalDropStaleForm);
  document.addEventListener("htmx:sendError", trackModalHandleConnectionLost);
  document.addEventListener("htmx:timeout", trackModalHandleConnectionLost);
}

document.addEventListener("alpine:init", () => {
  Alpine.data("mediaForm", () => ({
    autoFilled: {
      start_date: false,
      end_date: false,
    },
    suppressStatusDateAutofill: false,
    manualStartDate: false,
    // The End date is filled in where the user can see it, when the status says
    // it is finished (or Progress needs it), and never on save. endCleared
    // records an explicit "no end date" (the clear button or None).
    isNewForm: false,
    endCleared: false,
    // Track original values to detect intentionally empty dates
    original: {
      status: null,
      start_date: null,
      end_date: null,
    },

    syncStartDateFromProgress() {
      const progressField = this.$el.querySelector('[name="progress"]');
      const startDateField = this.$el.querySelector('[name="start_date"]');
      const endDateField = this.$el.querySelector('[name="end_date"]');

      if (
        !progressField ||
        progressField.type !== "text" ||
        !startDateField ||
        !endDateField ||
        this.manualStartDate ||
        (startDateField.value && !this.autoFilled.start_date)
      ) {
        return;
      }

      const progressValue = progressField.value.trim();
      if (!progressValue) {
        if (this.autoFilled.start_date) {
          startDateField.value = "";
          this.autoFilled.start_date = false;
          trackModalDispatchInputEvents(startDateField);
        }
        return;
      }

      const progressMinutes = trackModalParseProgressMinutes(progressValue);
      if (progressMinutes === null || progressMinutes <= 0) {
        return;
      }

      if (!endDateField.value && this.shouldDefaultEndDate()) {
        endDateField.value = this.getCurrentDateTime(endDateField);
        this.autoFilled.end_date = true;
        trackModalDispatchInputEvents(endDateField);
      }

      const endDateTime = trackModalParseLocalDateTime(endDateField.value);
      if (!endDateTime) {
        return;
      }

      const nextStartDate = trackModalFormatLocalDateTime(
        new Date(endDateTime.getTime() - progressMinutes * 60000),
      );
      if (startDateField.value === nextStartDate) {
        return;
      }

      startDateField.value = nextStartDate;
      this.autoFilled.start_date = true;
      trackModalDispatchInputEvents(startDateField);
    },

    // Completed means finished now, unless a date is already there.
    fillFinishedEndDate() {
      const statusField = this.$el.querySelector('[name="status"]');
      const endDateField = this.$el.querySelector('[name="end_date"]');
      if (statusField?.value !== "Completed" || endDateField?.value || !this.shouldDefaultEndDate()) {
        return;
      }
      endDateField.value = this.getCurrentDateTime(endDateField);
      this.autoFilled.end_date = true;
      trackModalDispatchInputEvents(endDateField);
    },

    // Whether an empty End date may be filled with "now": a new entry, or an
    // edit whose status changed to Completed / In progress. An explicit "no end
    // date" always wins.
    shouldDefaultEndDate() {
      const statusField = this.$el.querySelector('[name="status"]');
      const endDateField = this.$el.querySelector('[name="end_date"]');
      if (!statusField || !endDateField || this.endCleared) {
        return false;
      }
      const status = statusField.value;
      if (status !== "Completed" && status !== "In progress") {
        return false;
      }
      return this.isNewForm || status !== this.original.status;
    },

    init() {
      const statusField = this.$el.querySelector('[name="status"]');
      const endDateField = this.$el.querySelector('[name="end_date"]');
      const startDateField = this.$el.querySelector('[name="start_date"]');
      const progressField = this.$el.querySelector('[name="progress"]');
      const instanceIdField = this.$el.querySelector('[name="instance_id"]');

      // Check if this is a new form vs editing an existing record. Media forms
      // carry an instance_id; music/podcast trackers have none, so the modal
      // marks them with data-existing-instance instead (#1377).
      const isNewForm =
        (!instanceIdField || !instanceIdField.value) &&
        !("existingInstance" in this.$el.dataset);
      this.isNewForm = isNewForm;

      // Store original values for edit forms
      if (!isNewForm) {
        this.original.status = statusField?.value || null;
        this.original.start_date = startDateField?.value || null;
        this.original.end_date = endDateField?.value || null;
      }

      // Disable HTML5 validation on the form to prevent browser from blocking submission
      // We'll rely on Django backend validation instead
      const form = this.$el.tagName === "FORM" ? this.$el : this.$el.closest("form");
      if (form) {
        // Set novalidate attribute (Safari sometimes needs both the attribute and property)
        form.setAttribute("novalidate", "novalidate");
        form.noValidate = true;

        // Also explicitly remove required from date fields for Safari compatibility
        if (endDateField) {
          endDateField.removeAttribute("required");
          endDateField.required = false;
        }
        if (startDateField) {
          startDateField.removeAttribute("required");
          startDateField.required = false;
        }

        // Safari-specific: Also handle form submission to prevent validation
        form.addEventListener(
          "submit",
          () => {
            // Ensure novalidate is set right before submission
            form.setAttribute("novalidate", "novalidate");
            form.noValidate = true;

            // Remove required from date fields one more time
            if (endDateField) {
              endDateField.removeAttribute("required");
              endDateField.required = false;
            }
            if (startDateField) {
              startDateField.removeAttribute("required");
              startDateField.required = false;
            }
          },
          { capture: true },
        );
      }

      if (
        progressField &&
        progressField.type === "text" &&
        startDateField &&
        endDateField
      ) {
        const syncStartDateFromProgress = () => this.syncStartDateFromProgress();
        progressField.addEventListener("input", syncStartDateFromProgress);
        endDateField.addEventListener("input", syncStartDateFromProgress);
        startDateField.addEventListener("input", (event) => {
          if (!event.isTrusted) {
            return;
          }

          this.manualStartDate = Boolean(startDateField.value);
          if (this.manualStartDate) {
            this.autoFilled.start_date = false;
            const sentinel =
              this.$el.querySelector('[name="start_date_cleared"]') ??
              this.$el.closest("form")?.querySelector('[name="start_date_cleared"]');
            if (sentinel) {
              sentinel.value = "";
            }
          }
        });

        if (isNewForm && progressField.value.trim() && endDateField.value) {
          this.syncStartDateFromProgress();
        }
      }

      if (isNewForm) {
        this.fillFinishedEndDate();
      }
      if (isNewForm && statusField && statusField.value === "In progress") {
        this.syncStartDateFromProgress();
      }

      // Status change handler
      if (statusField) {
        statusField.addEventListener("change", (e) => {
          const status = e.target.value;

          if (this.suppressStatusDateAutofill) {
            return;
          }

          // Clear previously auto-filled fields when status changes
          if (this.autoFilled.start_date && startDateField) {
            startDateField.value = "";
            this.autoFilled.start_date = false;
            trackModalDispatchInputEvents(startDateField);
          }
          if (this.autoFilled.end_date && endDateField) {
            endDateField.value = "";
            this.autoFilled.end_date = false;
            trackModalDispatchInputEvents(endDateField);
          }

          // A new status re-arms the default End date.
          this.endCleared = false;

          this.fillFinishedEndDate();
          if (status === "Completed" || status === "In progress") {
            this.syncStartDateFromProgress();
          }
        });
      }
    },

    getCurrentDateTime(field) {
      const date = new Date();
      const isDateTime =
        field.type === "datetime-local" || field.dataset.trackTime === "true";

      // toISOString is UTC, so shift first to keep this device's day and time.
      return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
        .toISOString()
        .slice(0, isDateTime ? 16 : 10);
    },
  }));
});
