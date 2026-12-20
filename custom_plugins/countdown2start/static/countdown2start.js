(function () {
  "use strict";

  var STORAGE_KEY = "countdown2start_button_mode";
  var MODE_RACE = "start_race";
  var MODE_COUNTDOWN = "start_countdown";

  var supportsPopover = Object.hasOwn(HTMLElement.prototype, "popover");
  var supportsInvoker = "commandForElement" in HTMLButtonElement.prototype;
  var supportsAnchor =
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("position-area: block-end");
  var supportsFocusgroup = "focusGroup" in HTMLElement.prototype;

  function loadSavedMode() {
    try {
      var saved = window.localStorage.getItem(STORAGE_KEY);
      if (saved === MODE_COUNTDOWN || saved === MODE_RACE) {
        return saved;
      }
    } catch (_err) {
      // Ignore storage errors (private browsing / restricted storage)
    }
    return MODE_RACE;
  }

  function saveMode(mode) {
    try {
      window.localStorage.setItem(STORAGE_KEY, mode);
    } catch (_err) {
      // Ignore storage errors
    }
  }

  function initCountdown2StartDropdown() {
    var startBtn = document.getElementById("start_race");
    if (!startBtn || startBtn.closest(".countdown2start-split")) {
      return;
    }

    var originalNarrow =
      (startBtn.querySelector(".narrow") &&
        startBtn.querySelector(".narrow").textContent) ||
      "Start";
    var originalWide =
      (startBtn.querySelector(".wide") &&
        startBtn.querySelector(".wide").textContent) ||
      "Start Race";

    var wrapper = document.createElement("span");
    wrapper.className = "countdown2start-split";
    startBtn.parentNode.insertBefore(wrapper, startBtn);
    wrapper.appendChild(startBtn);

    var trigger = document.createElement("button");
    trigger.id = "countdown2start_menu_trigger";
    trigger.className = "countdown2start-toggle";
    trigger.type = "button";
    trigger.setAttribute("aria-label", "Select start mode");
    trigger.setAttribute("aria-haspopup", "menu");
    trigger.setAttribute("aria-expanded", "false");
    trigger.innerHTML = '<span aria-hidden="true">&#9662;</span>';

    if (supportsInvoker) {
      trigger.setAttribute("commandfor", "countdown2start_menu");
      trigger.setAttribute("command", "toggle-popover");
    } else if (supportsPopover) {
      trigger.setAttribute("popovertarget", "countdown2start_menu");
    }

    var popover = document.createElement("div");
    popover.id = "countdown2start_menu";
    popover.className = "countdown2start-menu";
    popover.setAttribute("popover", "auto");

    var menuGroup = document.createElement("div");
    menuGroup.setAttribute("focusgroup", "menu nomemory");
    menuGroup.setAttribute("aria-labelledby", trigger.id);

    var modeRadioGroup = document.createElement("div");
    modeRadioGroup.setAttribute("role", "group");
    modeRadioGroup.setAttribute("aria-label", "Start button mode");

    var itemModeRace = createRadioItem(originalWide, MODE_RACE);
    var itemModeCountdown = createRadioItem("Start Countdown", MODE_COUNTDOWN);
    modeRadioGroup.appendChild(itemModeRace);
    modeRadioGroup.appendChild(itemModeCountdown);

    var cancelSeparator = document.createElement("hr");
    cancelSeparator.setAttribute("aria-hidden", "true");
    cancelSeparator.hidden = true;

    var itemCancelCountdown = document.createElement("button");
    itemCancelCountdown.type = "button";
    itemCancelCountdown.textContent = "Cancel Countdown";
    itemCancelCountdown.dataset.action = "cancel_countdown";
    itemCancelCountdown.hidden = true;

    menuGroup.appendChild(modeRadioGroup);
    menuGroup.appendChild(cancelSeparator);
    menuGroup.appendChild(itemCancelCountdown);
    popover.appendChild(menuGroup);

    wrapper.appendChild(trigger);
    wrapper.appendChild(popover);

    var currentMode = loadSavedMode();
    var countdownRunning = false;
    var savedClockText = null;
    var enterOnOpen = false;
    var pointerTriggered = false;

    function updateTopClock(data) {
      var clocks = document.querySelectorAll(".timing-clock");
      var displays = document.querySelectorAll(".timing-clock .time-display");
      if (!displays.length) {
        return;
      }
      if (data && typeof data.clock === "string" && data.clock.length > 0) {
        if (savedClockText === null) {
          savedClockText = displays[0].textContent;
        }
        clocks.forEach(function (clockEl) {
          clockEl.classList.add("staging");
        });
        displays.forEach(function (el) {
          el.textContent = data.clock;
        });
      } else if (data && data.restore_clock && savedClockText !== null) {
        var toRestore = savedClockText;
        savedClockText = null;
        clocks.forEach(function (clockEl) {
          clockEl.classList.remove("staging");
        });
        displays.forEach(function (el) {
          el.textContent = toRestore;
        });
      } else if (!countdownRunning) {
        savedClockText = null;
      }
    }

    function createRadioItem(label, mode) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "menuitemradio");
      btn.setAttribute("aria-checked", "false");
      btn.textContent = label;
      btn.dataset.mode = mode;
      return btn;
    }

    function setStartButtonLabel(narrowText, wideText) {
      var narrowEl = startBtn.querySelector(".narrow");
      var wideEl = startBtn.querySelector(".wide");
      if (narrowEl && wideEl) {
        narrowEl.textContent = narrowText;
        wideEl.textContent = wideText;
      } else {
        startBtn.textContent = wideText;
      }
    }

    function syncButtonUI() {
      itemModeRace.setAttribute(
        "aria-checked",
        currentMode === MODE_RACE ? "true" : "false"
      );
      itemModeCountdown.setAttribute(
        "aria-checked",
        currentMode === MODE_COUNTDOWN ? "true" : "false"
      );

      if (countdownRunning) {
        setStartButtonLabel("Cancel", "Cancel Countdown");
      } else if (currentMode === MODE_COUNTDOWN) {
        setStartButtonLabel("Countdown", "Start Countdown");
      } else {
        setStartButtonLabel(originalNarrow, originalWide);
      }

      var startDisabled = startBtn.disabled;
      trigger.disabled = startDisabled && !countdownRunning;
      cancelSeparator.hidden = !countdownRunning;
      itemCancelCountdown.hidden = !countdownRunning;
      itemCancelCountdown.disabled = !countdownRunning;
    }

    function selectMode(mode) {
      if (mode !== MODE_RACE && mode !== MODE_COUNTDOWN) {
        return;
      }
      currentMode = mode;
      saveMode(mode);
      syncButtonUI();
    }

    function isMenuOpen() {
      if (supportsPopover) {
        return popover.matches(":popover-open");
      }
      return popover.classList.contains(":popover-open");
    }

    function openMenu() {
      if (supportsPopover) {
        popover.showPopover();
      } else {
        popover.classList.add(":popover-open");
        onMenuToggle(true);
      }
    }

    function closeMenu(restoreFocus) {
      if (!isMenuOpen()) {
        return;
      }
      if (supportsPopover) {
        popover.hidePopover();
      } else {
        popover.classList.remove(":popover-open");
        onMenuToggle(false);
      }
      if (restoreFocus) {
        trigger.focus({ preventScroll: true });
      }
    }

    function getEnabledItems() {
      return Array.prototype.slice
        .call(menuGroup.querySelectorAll("button"))
        .filter(function (btn) {
          return !btn.hidden && !btn.disabled;
        });
    }

    function positionFallback() {
      if (supportsAnchor) {
        return;
      }
      var rect = trigger.getBoundingClientRect();
      var menuRect = popover.getBoundingClientRect();
      var gap = 4;
      var top = rect.bottom + gap;
      if (top + menuRect.height > window.innerHeight - gap) {
        top = Math.max(gap, rect.top - menuRect.height - gap);
      }
      var left = Math.min(rect.left, window.innerWidth - menuRect.width - gap);
      left = Math.max(gap, left);
      popover.style.top = top + "px";
      popover.style.left = left + "px";
    }

    function onMenuToggle(open) {
      trigger.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) {
        syncButtonUI();
        positionFallback();
        if (enterOnOpen) {
          var items = getEnabledItems();
          if (items.length > 0) {
            items[0].focus({ preventScroll: true });
          }
        } else {
          trigger.focus({ preventScroll: true });
        }
        enterOnOpen = false;
      } else {
        enterOnOpen = false;
      }
    }

    // Intercept clicks on #start_race in capture phase when in Countdown mode
    // or while a countdown is running so RotorHazard's native stage_race does not fire.
    startBtn.addEventListener(
      "click",
      function (event) {
        if (countdownRunning) {
          event.preventDefault();
          event.stopImmediatePropagation();
          if (typeof window.socket !== "undefined" && window.socket) {
            window.socket.emit("countdown2start_cancel");
          }
          return;
        }
        if (currentMode === MODE_COUNTDOWN) {
          event.preventDefault();
          event.stopImmediatePropagation();
          if (startBtn.disabled) {
            return;
          }
          if (typeof window.initSpeak === "function") {
            window.initSpeak(event);
          }
          if (typeof window.socket !== "undefined" && window.socket) {
            window.socket.emit("countdown2start_begin");
          }
        }
      },
      true
    );

    trigger.addEventListener("pointerdown", function () {
      pointerTriggered = true;
    });

    trigger.addEventListener("click", function () {
      if (!pointerTriggered) {
        enterOnOpen = true;
      }
      pointerTriggered = false;
      if (!supportsPopover) {
        if (isMenuOpen()) {
          closeMenu(false);
        } else {
          openMenu();
        }
      }
    });

    trigger.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        enterOnOpen = true;
        if (!isMenuOpen()) {
          trigger.click();
        } else {
          var items = getEnabledItems();
          if (items.length > 0) {
            items[0].focus({ preventScroll: true });
          }
        }
      }
    });

    if (supportsPopover) {
      popover.addEventListener("toggle", function (event) {
        onMenuToggle(event.newState === "open");
      });
    } else {
      document.addEventListener("click", function (event) {
        if (
          isMenuOpen() &&
          !popover.contains(event.target) &&
          !trigger.contains(event.target)
        ) {
          closeMenu(false);
        }
      });
    }

    if (!supportsFocusgroup) {
      menuGroup.setAttribute("role", "menu");
      Array.prototype.slice
        .call(menuGroup.querySelectorAll("button:not([role])"))
        .forEach(function (item) {
          item.setAttribute("role", "menuitem");
        });

      menuGroup.addEventListener(
        "keydown",
        function (event) {
          if (["ArrowDown", "ArrowUp", "Home", "End"].indexOf(event.key) === -1) {
            return;
          }
          var items = getEnabledItems();
          var current = items.indexOf(document.activeElement);
          if (current < 0 || items.length === 0) {
            return;
          }
          var next =
            event.key === "Home"
              ? 0
              : event.key === "End"
              ? items.length - 1
              : (current + (event.key === "ArrowUp" ? -1 : 1) + items.length) %
                items.length;
          event.preventDefault();
          event.stopImmediatePropagation();
          items[next].focus({ preventScroll: true });
        },
        true
      );
    }

    menuGroup.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeMenu(true);
      } else if (event.key === "Tab") {
        closeMenu(false);
      }
    });

    menuGroup.addEventListener("click", function (event) {
      var btn = event.target.closest("button");
      if (!btn || btn.disabled) {
        return;
      }

      if (btn.dataset.mode) {
        selectMode(btn.dataset.mode);
        closeMenu(false);
        return;
      }

      if (btn.dataset.action === "cancel_countdown") {
        closeMenu(false);
        if (typeof window.socket !== "undefined" && window.socket) {
          window.socket.emit("countdown2start_cancel");
        }
      }
    });

    document.addEventListener("focusin", function (event) {
      if (
        isMenuOpen() &&
        !popover.contains(event.target) &&
        !trigger.contains(event.target)
      ) {
        closeMenu(false);
      }
    });

    var observer = new MutationObserver(syncButtonUI);
    observer.observe(startBtn, { attributes: true, attributeFilter: ["disabled"] });
    syncButtonUI();

    function bindSocketEvents() {
      if (
        typeof window.socket !== "undefined" &&
        window.socket &&
        typeof window.socket.on === "function"
      ) {
        window.socket.on("countdown2start_state", function (data) {
          countdownRunning = Boolean(data && data.running);
          updateTopClock(data);
          syncButtonUI();
        });
        return true;
      }
      return false;
    }

    if (!bindSocketEvents()) {
      var attempts = 0;
      var pollTimer = setInterval(function () {
        attempts += 1;
        if (bindSocketEvents() || attempts >= 40) {
          clearInterval(pollTimer);
        }
      }, 250);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initCountdown2StartDropdown);
  } else {
    initCountdown2StartDropdown();
  }
})();
