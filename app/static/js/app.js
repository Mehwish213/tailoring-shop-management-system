// Ask for confirmation before destructive actions: <form data-confirm="Are you sure?">
document.addEventListener("submit", function (event) {
  var message = event.target.getAttribute("data-confirm");
  if (message && !window.confirm(message)) { event.preventDefault(); }
});

document.addEventListener("submit", function (event) {
  if (event.defaultPrevented || !(event.target instanceof HTMLFormElement)) return;
  var submitter = event.submitter;
  if (!submitter || !submitter.matches('button[type="submit"], input[type="submit"], button:not([type])')) {
    return;
  }
  submitter.setAttribute("aria-busy", "true");
});

window.addEventListener("pageshow", function () {
  document.querySelectorAll('[aria-busy="true"]').forEach(function (button) {
    button.removeAttribute("aria-busy");
  });
});

document.querySelectorAll(".gallery-card .gallery-image").forEach(function (image) {
  function markLoaded() {
    image.classList.remove("is-loading");
    image.classList.add("is-loaded");
  }

  if (image.complete) {
    if (image.naturalWidth > 0) markLoaded();
    return;
  }
  image.classList.add("is-loading");
  image.addEventListener("load", markLoaded, { once: true });
});

document.addEventListener("click", function (event) {
  var themeToggle = event.target.closest("[data-theme-toggle]");
  if (themeToggle) {
    var nextTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = nextTheme;
    document.documentElement.setAttribute("data-bs-theme", nextTheme);
    var icon = themeToggle.querySelector("[data-theme-icon]");
    if (icon) {
      icon.classList.toggle("bi-sun-fill", nextTheme === "light");
      icon.classList.toggle("bi-moon-fill", nextTheme === "dark");
    }
    var label = nextTheme === "dark" ? "Switch to light mode" : "Switch to dark mode";
    themeToggle.setAttribute("aria-label", label);
    themeToggle.setAttribute("title", label);
    try {
      localStorage.setItem("tailoring-theme", nextTheme);
    } catch (_error) {
      // The selected theme remains active until navigation even if storage is unavailable.
    }
    return;
  }

  var back = event.target.closest("[data-history-back]");
  if (back && document.referrer) {
    try {
      var previous = new URL(document.referrer);
      var forbidden = (back.getAttribute("data-forbidden-prefix") || "").split(",").filter(Boolean);
      if (previous.origin === window.location.origin && previous.pathname !== window.location.pathname &&
          !forbidden.some(function (prefix) { return previous.pathname.startsWith(prefix); })) {
        event.preventDefault();
        window.location.assign(previous.href);
      }
    } catch (_error) {
      // Keep the role-specific dashboard fallback link.
    }
  }

  var toggle = event.target.closest("[data-toggle-password]");
  if (toggle) {
    var input = document.getElementById(toggle.getAttribute("data-toggle-password"));
    if (input) {
      input.type = input.type === "password" ? "text" : "password";
      toggle.textContent = input.type === "password" ? "Show" : "Hide";
    }
  }
});

document.addEventListener("error", function (event) {
  var image = event.target;
  if (image instanceof HTMLImageElement && image.hasAttribute("data-image-fallback")) {
    image.removeAttribute("data-image-fallback");
    var fallback = image.getAttribute("data-image-fallback-src");
    image.removeAttribute("data-image-fallback-src");
    image.src = fallback || "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='640' height='360' viewBox='0 0 640 360'%3E%3Crect width='640' height='360' fill='%23f1f3f5'/%3E%3Ctext x='50%25' y='50%25' dominant-baseline='middle' text-anchor='middle' fill='%236c757d' font-family='sans-serif' font-size='20'%3EDesign preview unavailable%3C/text%3E%3C/svg%3E";
  }
}, true);

if (document.body.dataset.notificationsSocket === "enabled" && typeof window.io === "function") {
  var notificationSocket = window.io({ transports: ["websocket"] });

  notificationSocket.on("notification:new", function (notification) {
    document.querySelectorAll("[data-notification-count]").forEach(function (badge) {
      var count = Number.parseInt(badge.textContent, 10) || 0;
      badge.textContent = String(count + 1);
      badge.hidden = false;
    });

    var list = document.querySelector("[data-notification-list]");
    if (list && notification && notification.id) {
      var row = document.createElement("div");
      row.className = "list-group-item d-flex gap-3 notification-enter";
      row.dataset.notificationId = String(notification.id);

      var icon = document.createElement("i");
      icon.className = "bi bi-bell-fill text-primary fs-5";
      var content = document.createElement("div");
      content.className = "flex-grow-1";
      var title = document.createElement("div");
      title.className = "fw-semibold";
      title.textContent = notification.title || "New notification";
      var message = document.createElement("div");
      message.textContent = notification.message || "";
      content.append(title, message);

      if (notification.link && notification.link.startsWith("/") && !notification.link.startsWith("//")) {
        var link = document.createElement("a");
        link.href = notification.link;
        link.textContent = "Open";
        content.append(link);
      }

      row.append(icon, content);
      list.prepend(row);
    }

    var toastContainer = document.getElementById("live-notification-toasts");
    if (!toastContainer) {
      toastContainer = document.createElement("div");
      toastContainer.id = "live-notification-toasts";
      toastContainer.className = "toast-container position-fixed top-0 end-0 p-3";
      toastContainer.style.zIndex = "1090";
      document.body.append(toastContainer);
    }

    var toast = document.createElement("div");
    toast.className = "toast";
    toast.setAttribute("role", "status");
    toast.setAttribute("aria-live", "polite");
    var body = document.createElement("div");
    body.className = "toast-body";
    body.textContent = (notification.title || "New notification") +
      (notification.message ? ": " + notification.message : "");
    toast.append(body);
    toastContainer.append(toast);
    if (window.bootstrap && window.bootstrap.Toast) {
      var toastInstance = new window.bootstrap.Toast(toast, { delay: 6000 });
      toast.addEventListener("hidden.bs.toast", function () { toast.remove(); });
      toastInstance.show();
    } else {
      toast.textContent = body.textContent;
    }
  });
}
