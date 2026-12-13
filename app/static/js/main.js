/* Fbank: клиентская логика. Bootstrap и Chart.js лежат в static/vendor.
   Скрипт совместим с Content-Security-Policy без inline-кода. */
(function () {
  "use strict";

  // Переходы по внутреннему меню загружают только содержимое страницы.
  // Серверные маршруты и обычная отправка форм остаются без изменений.
  var navigationInProgress = false;
  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button !== 0 ||
        event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
        link.target === "_blank" || link.hasAttribute("download") ||
        link.hasAttribute("data-bs-toggle")) return;

    if (!link.matches(".app-nav a.nav-link, .admin-tabs a.admin-tab, .dock a.dock-item, a.brand")) return;
    var target;
    try { target = new URL(link.href, window.location.href); } catch (e) { return; }
    if (target.origin !== window.location.origin || target.pathname === window.location.pathname && target.search === window.location.search) return;

    event.preventDefault();
    if (navigationInProgress) return;
    navigationInProgress = true;
    link.setAttribute("aria-busy", "true");

    fetch(target.href, {
      method: "GET",
      credentials: "same-origin",
      headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "text/html" }
    }).then(function (response) {
      if (!response.ok || !response.url || new URL(response.url).origin !== window.location.origin) {
        throw new Error("Navigation request failed");
      }
      return response.text();
    }).then(function (html) {
      var nextDoc = new DOMParser().parseFromString(html, "text/html");
      var nextContent = nextDoc.querySelector("main.content");
      var currentContent = document.querySelector("main.content");
      if (!nextContent || !currentContent) throw new Error("Page content not found");

      currentContent.replaceWith(nextContent);
      var nextPageScripts = nextDoc.querySelector("#page-scripts");
      var currentPageScripts = document.querySelector("#page-scripts");
      if (nextPageScripts && currentPageScripts) currentPageScripts.replaceWith(nextPageScripts);
      if (nextDoc.title) document.title = nextDoc.title;
      document.documentElement.setAttribute("data-bs-theme",
        nextDoc.documentElement.getAttribute("data-bs-theme") || document.documentElement.getAttribute("data-bs-theme"));
      var nextBody = nextDoc.body;
      if (nextBody && nextBody.getAttribute("data-currency")) {
        document.body.setAttribute("data-currency", nextBody.getAttribute("data-currency"));
      }

      // Обновляем активный пункт меню, не перерисовывая боковую панель.
      var currentPath = new URL(response.url).pathname;
      document.querySelectorAll(".app-nav a.nav-link, .admin-tabs a.admin-tab, .dock a.dock-item").forEach(function (item) {
        var active = false;
        try {
          var itemPath = new URL(item.href, location.href).pathname;
          active = itemPath === currentPath || (itemPath !== "/" && currentPath.indexOf(itemPath + "/") === 0);
        } catch (e) {}
        item.classList.toggle("active", active);
        if (active) item.setAttribute("aria-current", "page");
        else item.removeAttribute("aria-current");
      });

      // Страничные скрипты (например, Chart.js) загружаются заново для нового содержимого.
      var scripts = nextDoc.querySelectorAll("#page-scripts script[src]");
      var chain = Promise.resolve();
      Array.prototype.forEach.call(scripts, function (oldScript) {
        chain = chain.then(function () {
          return new Promise(function (resolve) {
            var script = document.createElement("script");
            script.src = oldScript.getAttribute("src");
            script.onload = resolve;
            script.onerror = resolve;
            document.body.appendChild(script);
          });
        });
      });
      return chain.then(function () {
        history.pushState({ fbank: true }, "", response.url);
        window.dispatchEvent(new CustomEvent("fbank:page-loaded"));
        window.scrollTo(0, 0);
      });
    }).catch(function () {
      // При ошибке AJAX сохраняем надёжный обычный переход.
      window.location.href = target.href;
    }).finally(function () {
      navigationInProgress = false;
      link.removeAttribute("aria-busy");
    });
  });

  window.addEventListener("popstate", function () {
    // Кнопки «назад/вперёд» используют тот же механизм загрузки.
    var popLink = document.createElement("a");
    popLink.href = location.href;
    popLink.className = "nav-link";
    popLink.style.display = "none";
    popLink.setAttribute("data-spa-pop", "1");
    document.body.appendChild(popLink);
    // Вызов общего обработчика для popstate не нужен: загрузим страницу напрямую.
    fetch(location.href, { credentials: "same-origin", headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then(function (r) { return r.text(); })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        var content = doc.querySelector("main.content");
        var current = document.querySelector("main.content");
        if (content && current) current.replaceWith(content);
        var pageScripts = doc.querySelector("#page-scripts");
        var livePageScripts = document.querySelector("#page-scripts");
        if (pageScripts && livePageScripts) livePageScripts.replaceWith(pageScripts);
        if (doc.title) document.title = doc.title;
        document.querySelectorAll(".app-nav a.nav-link, .admin-tabs a.admin-tab, .dock a.dock-item").forEach(function (item) {
          var active = false;
          try {
            var itemPath = new URL(item.href, location.href).pathname;
            active = itemPath === location.pathname || (itemPath !== "/" && location.pathname.indexOf(itemPath + "/") === 0);
          } catch (e) {}
          item.classList.toggle("active", active);
          if (active) item.setAttribute("aria-current", "page"); else item.removeAttribute("aria-current");
        });
        var scripts = doc.querySelectorAll("#page-scripts script[src]");
        var chain = Promise.resolve();
        Array.prototype.forEach.call(scripts, function (oldScript) {
          chain = chain.then(function () { return new Promise(function (resolve) {
            var script = document.createElement("script"); script.src = oldScript.getAttribute("src");
            script.onload = resolve; script.onerror = resolve; document.body.appendChild(script);
          }); });
        });
        return chain.then(function () { window.dispatchEvent(new CustomEvent("fbank:page-loaded")); });
      }).catch(function () { window.location.reload(); })
      .finally(function () { popLink.remove(); });
  });

  function initPage() {
  // Цвета берём из CSS-переменных темы, чтобы графики совпадали с выбранным оформлением.
  function cssVar(name, fallback) {
    var value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value || fallback;
  }
  var COLORS = {
    income: cssVar("--ft-income", "#3f8f6f"),
    expense: cssVar("--ft-expense", "#c75b5f"),
    text: cssVar("--ft-muted", "#75726a"),
    grid: cssVar("--ft-border", "#e5e2db"),
    surface: cssVar("--ft-surface", "#ffffff"),
    // нейтральная палитра: песочное золото, тёплые серые и приглушённые природные оттенки
    palette: ["#d8c07a", "#c4ad74", "#c98f7e", "#8fae9a", "#7f93a6", "#a99bb0",
              "#c7b9a0", "#b0a89a", "#8d9a8f", "#c9a08f", "#a3b3bf", "#d0c3a8"]
  };


  var CURRENCY = document.body.getAttribute("data-currency") || "EUR";
  function formatEuro(value) {
    try {
      return new Intl.NumberFormat("ru-RU", { style: "currency", currency: CURRENCY }).format(value);
    } catch (e) {
      return value.toFixed(2) + " " + CURRENCY;
    }
  }


  // --- Работа с цветом (общая для оформления темы и редактора карты) ---
  function hexToRgb(hex) {
    return [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];
  }
  function rgbToHex(rgb) {
    return "#" + rgb.map(function (c) { return ("0" + Math.round(c).toString(16)).slice(-2); }).join("");
  }
  function luminance(hex) {
    var channels = hexToRgb(hex).map(function (c) {
      c = c / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  }
  function contrast(a, b) {
    var la = luminance(a), lb = luminance(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }
  function onColor(background) {
    return contrast(background, "#ffffff") >= contrast(background, "#111111") ? "#ffffff" : "#111111";
  }
  // Смесь двух цветов: доля weight первого цвета.
  function mixHex(first, second, weight) {
    var a = hexToRgb(first), b = hexToRgb(second);
    return rgbToHex([0, 1, 2].map(function (i) { return a[i] * weight + b[i] * (1 - weight); }));
  }

  var reduceMotion = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  // При переходе между разделами сохраняем положение страницы. Это особенно удобно,
  // когда длинный список открыт внизу, а нужно на минуту заглянуть в другой раздел.
  var scrollKey = "ft-navigation-scroll";
  var scrollTargetKey = "ft-navigation-target";
  try {
    var savedTarget = window.sessionStorage.getItem(scrollTargetKey);
    var savedPosition = window.sessionStorage.getItem(scrollKey);
    if (savedTarget === window.location.pathname && savedPosition !== null) {
      window.requestAnimationFrame(function () {
        window.scrollTo(0, Math.max(0, parseInt(savedPosition, 10) || 0));
      });
    }
    window.sessionStorage.removeItem(scrollKey);
    window.sessionStorage.removeItem(scrollTargetKey);
  } catch (storageError) { /* приватный режим браузера может запрещать sessionStorage */ }

  // Навигация остаётся обычной ссылочной и ничем не задерживается: переход начинается сразу.
  // Перед переходом лишь запоминаем прокрутку.
  document.querySelectorAll(".app-nav a.nav-link, .dock a.dock-item, a.brand").forEach(function (link) {
    link.addEventListener("click", function (event) {
      if (event.defaultPrevented || event.button !== 0 ||
          event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { return; }
      var href = link.getAttribute("href");
      if (!href || href.charAt(0) === "#" || link.target === "_blank" || link.hasAttribute("download")) { return; }
      if (link.matches(".app-nav a.nav-link, .dock a.dock-item")) {
        try {
          window.sessionStorage.setItem(scrollKey, String(window.scrollY || window.pageYOffset || 0));
          window.sessionStorage.setItem(scrollTargetKey, new URL(link.href, window.location.href).pathname);
        } catch (storageError) { /* без сохранения прокрутки переход всё равно работает */ }
      }
    });
  });
  // Боковое меню: вместо полосы прокрутки — затухание у края, если список продолжается.
  document.querySelectorAll(".sidebar .app-nav").forEach(function (nav) {
    var update = function () {
      nav.classList.toggle("can-up", nav.scrollTop > 4);
      nav.classList.toggle("can-down", nav.scrollTop + nav.clientHeight < nav.scrollHeight - 4);
    };
    nav.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    update();
    var active = nav.querySelector(".nav-link.active");
    if (active && active.scrollIntoView) { active.scrollIntoView({ block: "nearest" }); update(); }
  });

  // Банковская карта: при выборе плавно «приближается» в панель со всеми функциями (приём FLIP:
  // та же карта переезжает в панель, а анимация transform идёт от её прежнего места и размера).
  var bankCard = document.getElementById("bank-card");
  var cardSheet = document.getElementById("card-sheet");
  if (bankCard && cardSheet) {
    var homeSlot = document.getElementById("bank-card-slot");
    var sheetSlot = document.getElementById("sheet-card-slot");
    var closeButton = cardSheet.querySelector(".sheet-close");
    var sheetOpen = false, sheetBusy = false, lastFocused = null;
    var ZOOM_MS = 520, ZOOM_EASE = "cubic-bezier(.2, .75, .2, 1)";

    // Transform, при котором элемент, лежащий в прямоугольнике "to", выглядит так, как будто он в "from".
    var transformBetween = function (from, to) {
      return "translate(" + (from.left - to.left) + "px, " + (from.top - to.top) + "px) scale(" + (from.width / to.width) + ")";
    };
    var afterTransform = function (el, callback) {
      var done = false;
      var finish = function () {
        if (done) { return; }
        done = true;
        el.removeEventListener("transitionend", onEnd);
        callback();
      };
      var onEnd = function (event) { if (event.target === el && event.propertyName === "transform") { finish(); } };
      el.addEventListener("transitionend", onEnd);
      window.setTimeout(finish, ZOOM_MS + 120); // запасной вариант, если событие не придёт
    };
    var focusables = function () {
      return Array.prototype.slice.call(cardSheet.querySelectorAll('a[href], button:not([disabled])'));
    };

    var openSheet = function () {
      if (sheetOpen || sheetBusy) { return; }
      sheetBusy = true;
      sheetOpen = true;
      lastFocused = document.activeElement;
      var first = bankCard.getBoundingClientRect();
      cardSheet.hidden = false;
      document.body.classList.add("sheet-open");
      sheetSlot.appendChild(bankCard);
      bankCard.setAttribute("aria-expanded", "true");
      cardSheet.querySelectorAll(".sheet-tile").forEach(function (tile, index) { tile.style.setProperty("--i", index); });

      if (reduceMotion) {
        cardSheet.classList.add("is-open");
        sheetBusy = false;
        if (closeButton) { closeButton.focus(); }
        return;
      }
      var last = bankCard.getBoundingClientRect();
      bankCard.style.transition = "none";
      bankCard.style.transformOrigin = "top left";
      bankCard.style.transform = transformBetween(first, last);
      bankCard.getBoundingClientRect(); // применить начальное состояние до запуска анимации
      bankCard.style.transition = "transform " + ZOOM_MS + "ms " + ZOOM_EASE;
      bankCard.style.transform = "none";
      cardSheet.classList.add("is-open");
      afterTransform(bankCard, function () {
        bankCard.style.transition = "";
        bankCard.style.transform = "";
        sheetBusy = false;
      });
      if (closeButton) { closeButton.focus({ preventScroll: true }); }
    };

    var closeSheet = function () {
      if (!sheetOpen || sheetBusy) { return; }
      sheetBusy = true;
      var finish = function () {
        cardSheet.hidden = true;
        cardSheet.classList.remove("is-open");
        document.body.classList.remove("sheet-open");
        bankCard.style.transition = "";
        bankCard.style.transform = "";
        bankCard.setAttribute("aria-expanded", "false");
        sheetOpen = false;
        sheetBusy = false;
        if (lastFocused && lastFocused.focus) { lastFocused.focus({ preventScroll: true }); }
      };
      if (reduceMotion) {
        homeSlot.appendChild(bankCard);
        finish();
        return;
      }
      cardSheet.scrollTop = 0;
      var current = bankCard.getBoundingClientRect();
      var target = homeSlot.getBoundingClientRect();
      cardSheet.classList.remove("is-open");
      bankCard.style.transformOrigin = "top left";
      bankCard.style.transition = "transform " + ZOOM_MS + "ms " + ZOOM_EASE;
      bankCard.style.transform = transformBetween(target, current);
      afterTransform(bankCard, function () {
        bankCard.style.transition = "none";
        homeSlot.appendChild(bankCard);
        finish();
      });
    };

    bankCard.addEventListener("click", function () { if (!sheetOpen) { openSheet(); } });
    document.querySelectorAll("[data-open-sheet]").forEach(function (button) {
      button.addEventListener("click", function () { if (!sheetOpen) { openSheet(); } });
    });
    cardSheet.querySelectorAll("[data-sheet-close]").forEach(function (el) { el.addEventListener("click", closeSheet); });
    document.addEventListener("keydown", function (event) {
      if (!sheetOpen) { return; }
      if (event.key === "Escape") { event.preventDefault(); closeSheet(); return; }
      if (event.key === "Tab") {  // фокус не уходит за пределы открытой панели
        var items = focusables();
        if (!items.length) { return; }
        var firstItem = items[0], lastItem = items[items.length - 1];
        if (event.shiftKey && document.activeElement === firstItem) { event.preventDefault(); lastItem.focus(); }
        else if (!event.shiftKey && document.activeElement === lastItem) { event.preventDefault(); firstItem.focus(); }
      }
    });
  }

  // Ширина индикаторов прогресса (CSP не допускает style="..." в разметке).
  document.querySelectorAll("[data-width]").forEach(function (el) {
    var width = parseFloat(el.getAttribute("data-width"));
    if (!isNaN(width)) { el.style.width = Math.max(0, Math.min(100, width)) + "%"; }
  });

  // Автоматическая отправка формы выбора месяца.
  document.querySelectorAll("input[data-autosubmit]").forEach(function (input) {
    input.addEventListener("change", function () {
      if (input.value && input.form) { input.form.submit(); }
    });
  });

  // Форма операции: показываем только категории выбранного типа.
  var categorySelect = document.querySelector("[data-category-select]");
  if (categorySelect) {
    var kindRadios = document.querySelectorAll('input[name="kind"]');
    var syncCategories = function () {
      var checked = document.querySelector('input[name="kind"]:checked');
      var kind = checked ? checked.value : null;
      Array.prototype.forEach.call(categorySelect.options, function (option) {
        var optionKind = option.getAttribute("data-kind");
        var visible = !optionKind || !kind || optionKind === kind;
        option.hidden = !visible;
        option.disabled = !visible;
      });
      var selected = categorySelect.options[categorySelect.selectedIndex];
      if (selected && selected.disabled) { categorySelect.value = ""; }
    };
    kindRadios.forEach(function (radio) { radio.addEventListener("change", syncCategories); });
    syncCategories();
  }

  // Модальное окно удаления операции.
  var deleteTx = document.getElementById("deleteTransactionModal");
  if (deleteTx) {
    deleteTx.addEventListener("show.bs.modal", function (event) {
      var button = event.relatedTarget;
      if (!button) { return; }
      document.getElementById("deleteTransactionForm").action = button.getAttribute("data-action");
      document.getElementById("deleteTransactionSummary").textContent = button.getAttribute("data-summary") || "";
    });
  }

  // Модальное окно удаления продукта (счёт, карта, кредит).
  var deleteAccount = document.getElementById("deleteAccountModal");
  if (deleteAccount) {
    deleteAccount.addEventListener("show.bs.modal", function (event) {
      var button = event.relatedTarget;
      if (!button) { return; }
      document.getElementById("deleteAccountForm").action = button.getAttribute("data-action");
      document.getElementById("deleteAccountName").textContent = button.getAttribute("data-name") || "";
    });
  }

  // Форма продукта: подписи суммы зависят от типа (баланс или остаток долга).
  var accountForm = document.getElementById("account-form");
  if (accountForm) {
    var amountLabel = accountForm.querySelector("[data-account-amount-label]");
    var limitLabel = accountForm.querySelector("[data-account-limit-label]");
    var syncAccountLabels = function () {
      var checked = accountForm.querySelector('input[name="kind"]:checked');
      if (!checked) { return; }
      if (amountLabel) { amountLabel.textContent = checked.getAttribute("data-amount-label") || amountLabel.textContent; }
      if (limitLabel) { limitLabel.textContent = checked.getAttribute("data-limit-label") || limitLabel.textContent; }
    };
    accountForm.querySelectorAll('input[name="kind"]').forEach(function (radio) {
      radio.addEventListener("change", syncAccountLabels);
    });
    syncAccountLabels();
  }

  // Модальное окно удаления бюджета.
  var deleteBudget = document.getElementById("deleteBudgetModal");
  if (deleteBudget) {
    deleteBudget.addEventListener("show.bs.modal", function (event) {
      var button = event.relatedTarget;
      if (!button) { return; }
      document.getElementById("deleteBudgetForm").action = button.getAttribute("data-action");
      document.getElementById("deleteBudgetName").textContent = button.getAttribute("data-name") || "";
    });
  }

  // Модальное окно удаления категории: если есть операции — требуем выбрать категорию для переноса.
  var deleteCat = document.getElementById("deleteCategoryModal");
  if (deleteCat) {
    var reassignBlock = document.getElementById("reassignBlock");
    var reassignSelect = document.getElementById("reassignSelect");
    var deleteCatForm = document.getElementById("deleteCategoryForm");
    deleteCat.addEventListener("show.bs.modal", function (event) {
      var button = event.relatedTarget;
      if (!button) { return; }
      var count = parseInt(button.getAttribute("data-count"), 10) || 0;
      var kind = button.getAttribute("data-kind");
      var id = button.getAttribute("data-id");
      deleteCatForm.action = button.getAttribute("data-action");
      document.getElementById("deleteCategoryName").textContent = button.getAttribute("data-name") || "";
      document.getElementById("deleteCategoryCount").textContent = String(count);
      reassignBlock.classList.toggle("d-none", count === 0);
      reassignSelect.required = count > 0;
      reassignSelect.disabled = count === 0;
      reassignSelect.value = "";
      Array.prototype.forEach.call(reassignSelect.options, function (option) {
        if (!option.value) { return; }
        var allowed = option.getAttribute("data-kind") === kind && option.value !== id;
        option.hidden = !allowed;
        option.disabled = !allowed;
      });
    });
  }

  // Модальное окно удаления лозунга в админке.
  var adminSloganDelete = document.getElementById("adminSloganDeleteModal");
  if (adminSloganDelete) {
    adminSloganDelete.addEventListener("show.bs.modal", function (event) {
      var button = event.relatedTarget;
      if (!button) { return; }
      document.getElementById("adminSloganDeleteForm").action = button.getAttribute("data-action");
      document.getElementById("adminSloganDeleteText").textContent = button.getAttribute("data-text") || "";
    });
  }

  // Настройки оформления: живой предпросмотр и автосохранение — кнопка «Сохранить» не нужна.
  var themeData = document.getElementById("theme-data");
  var themeForm = document.getElementById("theme-form");
  if (themeData && themeForm) {
    var themeInfo = JSON.parse(themeData.textContent);
    var COLOR_KEYS = ["primary", "bg", "surface", "text", "muted", "border", "income", "expense"];

    var applyTheme = function (colors) {
      var root = document.documentElement;
      COLOR_KEYS.forEach(function (key) { root.style.setProperty("--ft-" + key, colors[key]); });
      root.style.setProperty("--ft-primary-rgb", hexToRgb(colors.primary).join(", "));
      root.style.setProperty("--ft-on-primary", onColor(colors.primary));
      var dark = luminance(colors.bg) < 0.179;
      root.setAttribute("data-bs-theme", dark ? "dark" : "light");
      root.style.setProperty("--ft-shadow-color", dark ? "rgba(0, 0, 0, 0.62)" : "rgba(36, 30, 12, 0.12)");
      // Строка состояния и Dynamic Island на iPhone берут цвет фона интерфейса.
      var themeMeta = document.querySelector('meta[name="theme-color"]');
      if (themeMeta) { themeMeta.setAttribute("content", colors.bg); }
      var schemeMeta = document.querySelector('meta[name="color-scheme"]');
      if (schemeMeta) { schemeMeta.setAttribute("content", dark ? "dark" : "light"); }
      root.style.background = colors.bg;
    };
    // Плавная смена цветов: класс на время перехода (или View Transitions API для выбора темы).
    var animateTimer = null;
    var withColorFade = function (change) {
      var root = document.documentElement;
      if (!reduceMotion) {
        root.classList.add("theme-animating");
        window.clearTimeout(animateTimer);
        animateTimer = window.setTimeout(function () { root.classList.remove("theme-animating"); }, 450);
      }
      change();
    };
    var withThemeTransition = function (change) {
      if (!reduceMotion && typeof document.startViewTransition === "function") {
        document.startViewTransition(change);
      } else {
        withColorFade(change);
      }
    };
    var inputFor = function (key) { return themeForm.querySelector('input[data-color-key="' + key + '"]'); };
    var showValues = function () {
      COLOR_KEYS.forEach(function (key) {
        var input = inputFor(key), label = themeForm.querySelector('[data-color-value="' + key + '"]');
        if (input && label) { label.textContent = input.value; }
      });
    };
    var currentColors = function () {
      var colors = {};
      COLOR_KEYS.forEach(function (key) { var input = inputFor(key); colors[key] = input ? input.value : "#000000"; });
      return colors;
    };

    document.querySelectorAll("[data-swatch]").forEach(function (dot) {
      dot.style.backgroundColor = dot.getAttribute("data-swatch");
    });
    // Автосохранение: форма уходит на сервер сама, как только выбрана тема или цвет.
    var saveNote = document.getElementById("theme-save-state");
    var saveTimer = null, saveSeq = 0;
    var setSaveState = function (text, failed) {
      if (!saveNote) { return; }
      saveNote.textContent = text;
      saveNote.classList.toggle("is-error", !!failed);
    };
    var saveTheme = function (extra) {
      var body = new FormData(themeForm);
      if (extra) { body.append(extra, "1"); }
      var seq = ++saveSeq;
      setSaveState("Сохраняем…", false);
      return fetch(themeForm.getAttribute("action"), {
        method: "POST", body: body, credentials: "same-origin",
        headers: { "X-Requested-With": "fetch", "Accept": "application/json" }
      }).then(function (response) {
        return response.json().then(function (data) { return { ok: response.ok && data.ok, data: data }; });
      }).then(function (result) {
        if (seq !== saveSeq) { return result; }
        if (!result.ok) { setSaveState("Не удалось сохранить. Попробуйте ещё раз.", true); return result; }
        var saved = themeForm.querySelector('input[name="theme"]:checked');
        if (saved && themeInfo.themes[saved.value] && result.data.colors) {
          themeInfo.themes[saved.value].colors = result.data.colors; // чтобы переключение тем помнило сохранённое
        }
        var warnings = result.data.warnings || [];
        setSaveState(warnings.length ? "Сохранено. " + warnings[0] : "Сохранено", false);
        return result;
      }).catch(function () {
        if (seq === saveSeq) { setSaveState("Нет связи с сервером. Изменения не сохранены.", true); }
      });
    };
    var scheduleSave = function (delay) {
      window.clearTimeout(saveTimer);
      saveTimer = window.setTimeout(saveTheme, delay);
    };
    themeForm.addEventListener("submit", function (event) { event.preventDefault(); });
    var resetButton = themeForm.querySelector('[name="reset"]');
    if (resetButton) {
      resetButton.addEventListener("click", function (event) {
        event.preventDefault();
        var checked = themeForm.querySelector('input[name="theme"]:checked');
        var chosen = checked && themeInfo.themes[checked.value];
        if (!chosen) { return; }
        window.clearTimeout(saveTimer);
        withThemeTransition(function () {
          COLOR_KEYS.forEach(function (key) { var input = inputFor(key); if (input) { input.value = chosen.defaults[key]; } });
          showValues();
          applyTheme(chosen.defaults);
        });
        saveTheme("reset");
      });
    }

    themeForm.querySelectorAll('input[name="theme"]').forEach(function (radio) {
      radio.addEventListener("change", function () {
        var chosen = themeInfo.themes[radio.value];
        if (!chosen) { return; }
        withThemeTransition(function () {
          COLOR_KEYS.forEach(function (key) { var input = inputFor(key); if (input) { input.value = chosen.colors[key]; } });
          showValues();
          applyTheme(chosen.colors);
        });
        scheduleSave(0);
      });
    });
    themeForm.querySelectorAll("input[data-color-key]").forEach(function (input) {
      input.addEventListener("input", function () {
        showValues();
        withColorFade(function () { applyTheme(currentColors()); });
        scheduleSave(500);
      });
    });
  }


  // Редактор карты: предпросмотр обновляется сразу при любом изменении формы (сохранение — на сервере).
  var cardForm = document.getElementById("card-form");
  var cardPreview = document.getElementById("card-preview");
  var cardData = document.getElementById("card-data");
  if (cardForm && cardPreview && cardData) {
    var cardInfo = JSON.parse(cardData.textContent);
    var field = function (name) { return cardForm.elements[name]; };
    // Как на сервере (card.gradient_text_color): белый текст, пока контраст не ниже 3:1, иначе тёмный.
    var cardTextColor = function (c1, c2) {
      return contrast(mixHex(c1, c2, 0.5), "#ffffff") >= 3 ? "#ffffff" : "#111111";
    };
    var checkedValue = function (name) {
      var node = cardForm.querySelector('input[name="' + name + '"]:checked');
      return node ? node.value : "";
    };
    var part = function (name) { return cardPreview.querySelector('[data-card="' + name + '"]'); };
    var themeColor = function (name, fallback) { return cssVar(name, fallback); };

    // Цвета, которые сейчас у выбранного стиля (для «Цвета темы» — смесь акцента и приглушённого цвета).
    var colorsOfStyle = function (style) {
      var preset = cardInfo.presets[style];
      if (preset && preset.c1 && preset.c2) { return [preset.c1, preset.c2]; }
      var primary = themeColor("--ft-primary", "#2b4a63");
      return [primary, mixHex(primary, themeColor("--ft-muted", "#6f6a82"), 0.8)];
    };
    var showPickerValues = function () {
      ["color1", "color2"].forEach(function (name) {
        var label = cardForm.querySelector('[data-color-label="' + name + '"]');
        if (label) { label.textContent = field(name).value; }
      });
    };
    var paintSwatch = function () {
      var swatch = cardForm.querySelector('[data-swatch-for="custom"]');
      if (!swatch) { return; }
      swatch.style.setProperty("--card-c1", field("color1").value);
      swatch.style.setProperty("--card-c2", field("color2").value);
      swatch.style.setProperty("--card-fg", cardTextColor(field("color1").value, field("color2").value));
    };

    var renderCard = function () {
      var style = checkedValue("style");
      var cardType = checkedValue("card_type") || "debit";
      cardPreview.setAttribute("data-card-style", style);
      cardPreview.setAttribute("data-card-type", cardType);
      cardPreview.setAttribute("data-pattern", checkedValue("pattern") || "none");
      if (style === "custom") {
        var c1 = field("color1").value, c2 = field("color2").value;
        cardPreview.style.setProperty("--card-c1", c1);
        cardPreview.style.setProperty("--card-c2", c2);
        cardPreview.style.setProperty("--card-fg", cardTextColor(c1, c2));
      } else {
        ["--card-c1", "--card-c2", "--card-fg"].forEach(function (name) { cardPreview.style.removeProperty(name); });
      }
      part("brand").textContent = field("brand").value.trim() || field("brand").placeholder;
      part("caption").textContent = field("caption").value.trim() || field("caption").placeholder;
      part("holder").textContent = (field("holder").value.trim() || cardInfo.defaultHolder).toUpperCase();
      part("balance").textContent = field("hide_balance").checked ? cardInfo.hiddenBalance : cardPreview.getAttribute("data-balance");
      part("chip").hidden = !field("show_chip").checked;
      var typeInfo = cardInfo.types && cardInfo.types[cardType];
      part("type").textContent = typeInfo ? typeInfo.tag : "DEBIT";

      var mode = field("number_mode").value;
      var number = part("number");
      var digits = field("number_digits").value.replace(/\D/g, "").slice(0, 4);
      number.hidden = mode === "hidden";
      number.textContent = mode === "custom" ? "•••• " + (digits || "••••") : cardInfo.autoNumber;
      document.getElementById("digits-block").hidden = mode !== "custom";
      paintSwatch();
    };

    cardForm.querySelectorAll('input[name="style"]').forEach(function (radio) {
      radio.addEventListener("change", function () {
        if (radio.value !== "custom") {
          var colors = colorsOfStyle(radio.value);
          field("color1").value = colors[0];
          field("color2").value = colors[1];
          showPickerValues();
        }
        renderCard();
      });
    });
    ["color1", "color2"].forEach(function (name) {
      field(name).addEventListener("input", function () {
        document.getElementById("style-custom").checked = true;  // свой цвет = «свой» стиль
        showPickerValues();
        renderCard();
      });
    });
    cardForm.addEventListener("input", renderCard);
    cardForm.addEventListener("change", renderCard);
    showPickerValues();
    renderCard();
  }

  // Графики Chart.js.
  var dataNode = document.getElementById("chart-data");
  if (dataNode && window.Chart) {
    var data = JSON.parse(dataNode.textContent);
    Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
    Chart.defaults.color = COLORS.text;
    Chart.defaults.borderColor = COLORS.grid;

    var expenseCanvas = document.getElementById("expenseChart");
    if (expenseCanvas && data.expense && data.expense.values.length) {
      new Chart(expenseCanvas, {
        type: "doughnut",
        data: {
          labels: data.expense.labels,
          datasets: [{
            data: data.expense.values,
            backgroundColor: data.expense.values.map(function (_, i) { return COLORS.palette[i % COLORS.palette.length]; }),
            borderWidth: 2,
            borderColor: COLORS.surface
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          cutout: "58%",
          plugins: {
            legend: { position: "bottom", labels: { boxWidth: 10, usePointStyle: true, pointStyle: "rect" } },
            tooltip: { callbacks: { label: function (ctx) { return " " + ctx.label + ": " + formatEuro(ctx.parsed); } } }
          }
        }
      });
    }

    var monthlyCanvas = document.getElementById("monthlyChart");
    if (monthlyCanvas && data.monthly) {
      new Chart(monthlyCanvas, {
        type: "bar",
        data: {
          labels: data.monthly.labels,
          datasets: [
            { label: "Доходы", data: data.monthly.income, backgroundColor: COLORS.income, borderRadius: 0 },
            { label: "Расходы", data: data.monthly.expense, backgroundColor: COLORS.expense, borderRadius: 0 }
          ]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: "bottom", labels: { usePointStyle: true, pointStyle: "rect" } },
            tooltip: { callbacks: { label: function (ctx) { return " " + ctx.dataset.label + ": " + formatEuro(ctx.parsed.y); } } }
          },
          scales: {
            y: { beginAtZero: true, ticks: { callback: function (v) { return formatEuro(v); } }, grid: { color: COLORS.grid } },
            x: { grid: { display: false } }
          }
        }
      });
    }
  }

  // Горячая линия: новые сообщения подгружаются без перезагрузки страницы.
  var supportChat = document.getElementById("support-chat");
  if (supportChat) {
    var supportThread = document.getElementById("support-thread");
    var supportPollUrl = supportChat.getAttribute("data-poll-url");
    var supportAfter = parseInt(supportChat.getAttribute("data-after") || "0", 10) || 0;
    var supportStatus = document.getElementById("support-status");

    var scrollSupport = function () {
      if (supportThread) { supportThread.scrollTop = supportThread.scrollHeight; }
    };
    scrollSupport();

    var buildSupportMessage = function (data) {
      var node = document.createElement("div");
      node.className = "support-msg" + (data.mine ? " is-mine" : "") + (data.staff ? " is-staff" : "") + (data.internal ? " is-internal" : "");
      node.id = "msg-" + data.id;
      node.setAttribute("data-message-id", String(data.id));

      var head = document.createElement("div");
      head.className = "support-msg-head";
      var author = document.createElement("span");
      author.className = "support-msg-author";
      author.textContent = data.author || "";
      if (data.staff) {
        var role = document.createElement("span");
        role.className = "support-msg-role" + (data.internal ? " support-msg-role-note" : "");
        role.textContent = data.internal ? "заметка" : "помощник";
        author.appendChild(role);
      }
      var time = document.createElement("time");
      time.textContent = data.time || "";
      head.appendChild(author);
      head.appendChild(time);

      var body = document.createElement("div");
      body.className = "support-msg-body";
      body.textContent = data.body || "";

      node.appendChild(head);
      node.appendChild(body);
      return node;
    };

    var applySupportStatus = function (status, label) {
      if (!supportStatus || !status) { return; }
      if (label) { supportStatus.textContent = label; }
      supportStatus.className = "support-status support-status-" + status;
      supportStatus.setAttribute("data-status", status);
    };

    var pollSupport = function () {
      if (document.hidden) { return; }
      fetch(supportPollUrl + "?after=" + encodeURIComponent(supportAfter), {
        headers: { "X-Requested-With": "XMLHttpRequest" },
        credentials: "same-origin"
      }).then(function (response) {
        return response.ok ? response.json() : null;
      }).then(function (data) {
        if (!data) { return; }
        applySupportStatus(data.status, data.status_label);
        (data.messages || []).forEach(function (message) {
          if (!message || message.id <= supportAfter) { return; }
          if (!document.getElementById("msg-" + message.id)) {
            supportThread.appendChild(buildSupportMessage(message));
          }
          supportAfter = message.id;
        });
        scrollSupport();
      }).catch(function () { /* сеть недоступна — попробуем в следующий раз */ });
    };
    window.setInterval(pollSupport, 7000);

    var supportReply = supportChat.querySelector(".support-reply textarea");
    if (supportReply) {
      supportReply.addEventListener("keydown", function (event) {
        if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
          event.preventDefault();
          if (supportReply.form) { supportReply.form.submit(); }
        }
      });
      supportReply.focus();
    }

    // Быстрые ответы помощника: подставляем готовый текст в поле сообщения.
    supportChat.querySelectorAll("[data-canned]").forEach(function (button) {
      button.addEventListener("click", function () {
        var text = button.getAttribute("data-canned") || "";
        if (!text || !supportReply) { return; }
        var current = supportReply.value.trim();
        supportReply.value = current ? current + "\n\n" + text : text;
        supportReply.focus();
        supportReply.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
  }
  } // initPage

  document.addEventListener("fbank:page-loaded", initPage);
  initPage();
})();
