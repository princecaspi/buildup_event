(function () {
  "use strict";

  // ۱. تبدیل ارقام فارسی/عربی به انگلیسی و فرمت زندهٔ مبلغ
  const FA_MAP = {
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
  };
  function toEnglishDigits(str) {
    return String(str || "").replace(/[۰-۹٠-٩]/g, ch => FA_MAP[ch] || ch);
  }

  document.querySelectorAll(".js-money-input").forEach(input => {
    input.addEventListener("input", () => {
      const allowNeg = input.dataset.allowNegative === "true";
      const raw = toEnglishDigits(input.value).replace(/[,٬،\s_]/g, "");
      const isNeg = allowNeg && raw.startsWith("-");
      const digits = raw.replace(/[^0-9]/g, "");
      input.value = digits ? (isNeg ? "-" : "") + Number(digits).toLocaleString("en-US") : (isNeg ? "-" : "");
    });
  });

  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement)) return;
    form.querySelectorAll("input[type='text'], input[type='tel'], input[type='number'], .js-money-input").forEach(el => {
      if (el.value) el.value = toEnglishDigits(el.value);
    });
  });

  // ۲. مدیریت بومی مودال‌ها و منوی کشویی (جایگزین سبک Bootstrap JS)
  document.addEventListener("click", (e) => {
    const trigger = e.target.closest("[data-bs-toggle]");
    if (trigger) {
      const type = trigger.getAttribute("data-bs-toggle");
      const targetSel = trigger.getAttribute("data-bs-target") || trigger.getAttribute("href");
      const target = targetSel ? document.querySelector(targetSel) : null;
      if (target && (type === "modal" || type === "offcanvas")) {
        e.preventDefault();
        target.classList.add("show");
      }
    }

    const dismiss = e.target.closest("[data-bs-dismiss]");
    if (dismiss) {
      const box = dismiss.closest(".modal, .offcanvas");
      if (box) box.classList.remove("show");
    }

    if (e.target.classList && e.target.classList.contains("modal")) {
      e.target.classList.remove("show");
    }
  });

  // ۳. پنجرهٔ شیشه‌ای تأیید حذف (جایگزین سبک SweetAlert2)
  const overlay = document.getElementById("hzConfirmOverlay");
  const cTitle = document.getElementById("hzConfirmTitle");
  const cText = document.getElementById("hzConfirmText");
  const cOk = document.getElementById("hzConfirmOk");
  const cCancel = document.getElementById("hzConfirmCancel");
  let pendingForm = null;

  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement) || !form.classList.contains("js-confirm-delete")) return;
    if (form.dataset.confirmed === "true") return;

    e.preventDefault();
    pendingForm = form;
    if (overlay && cTitle && cText && cOk) {
      cTitle.textContent = form.dataset.title || "تأیید حذف";
      cText.textContent = form.dataset.text || "آیا از انجام این عملیات مطمئن هستید؟";
      cOk.textContent = form.dataset.confirmText || "بله، حذف شود";
      overlay.classList.remove("d-none");
    } else if (window.confirm(form.dataset.text || "آیا مطمئن هستید؟")) {
      form.dataset.confirmed = "true";
      form.submit();
    }
  });

  if (cCancel && overlay) {
    cCancel.addEventListener("click", () => {
      overlay.classList.add("d-none");
      pendingForm = null;
    });
  }
  if (cOk && overlay) {
    cOk.addEventListener("click", () => {
      overlay.classList.add("d-none");
      if (pendingForm) {
        pendingForm.dataset.confirmed = "true";
        pendingForm.submit();
        pendingForm = null;
      }
    });
  }

  // ۴. نمایش خودکار پیام‌های Django به شکل Toast شیشه‌ای
  const toastWrap = document.getElementById("hzToastContainer");
  const msgEl = document.getElementById("django-messages-json");
  if (toastWrap && msgEl) {
    try {
      const msgs = JSON.parse(msgEl.textContent);
      msgs.forEach(m => {
        const div = document.createElement("div");
        const lvl = m.level.includes("success") ? "success" : m.level.includes("error") || m.level.includes("danger") ? "error" : m.level.includes("warning") ? "warning" : "info";
        div.className = `hz-toast ${lvl}`;
        div.textContent = m.text;
        toastWrap.appendChild(div);
        setTimeout(() => div.remove(), 4200);
      });
    } catch (_) {}
  }

  // ۵. موتور نمودار خطی فوق‌سبک (جایگزین آفلاین Chart.js برای داشبورد، جهان‌های موازی و کارنامه دقت)
  if (typeof window.Chart === "undefined") {
    window.Chart = class SimpleLineChart {
      constructor(canvas, config) {
        this.canvas = canvas;
        this.data = config.data || { labels: [], datasets: [] };
        this.update();
        window.addEventListener("resize", () => this.update());
      }
      update() {
        const canvas = this.canvas;
        const rect = canvas.parentElement ? canvas.parentElement.getBoundingClientRect() : { width: 600, height: 280 };
        const w = Math.max(300, Math.floor(rect.width));
        const h = Math.max(240, Math.floor(rect.height || 280));
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, w, h);

        const labels = this.data.labels || [];
        const datasets = (this.data.datasets || []).filter(ds => !ds.hidden && Array.isArray(ds.data) && ds.data.length);
        if (!labels.length || !datasets.length) return;

        let minVal = Infinity, maxVal = -Infinity;
        datasets.forEach(ds => ds.data.forEach(v => {
          const n = Number(v || 0);
          if (n < minVal) minVal = n;
          if (n > maxVal) maxVal = n;
        }));
        if (minVal === maxVal) { minVal -= 10; maxVal += 10; }
        const pad = { top: 20, right: 20, bottom: 44, left: 68 };
        const cw = w - pad.left - pad.right;
        const ch = h - pad.top - pad.bottom;

        // خطوط راهنمای افقی
        ctx.strokeStyle = "rgba(255,255,255,0.1)";
        ctx.fillStyle = "#9ec5d1";
        ctx.font = "11px Tahoma, sans-serif";
        ctx.textAlign = "right";
        for (let i = 0; i <= 4; i++) {
          const y = pad.top + (ch * i) / 4;
          const val = Math.round(maxVal - ((maxVal - minVal) * i) / 4);
          ctx.beginPath();
          ctx.moveTo(pad.left, y);
          ctx.lineTo(w - pad.right, y);
          ctx.stroke();
          ctx.fillText(val.toLocaleString("en-US"), pad.left - 8, y + 4);
        }

        // برچسب ماه‌ها روی محور افقی
        ctx.textAlign = "center";
        const step = Math.max(1, Math.ceil(labels.length / 8));
        labels.forEach((lbl, i) => {
          if (i % step !== 0 && i !== labels.length - 1) return;
          const x = pad.left + (labels.length === 1 ? cw / 2 : (cw * i) / (labels.length - 1));
          ctx.fillText(lbl, x, h - 22);
        });

        // رسم خطوط هر سری داده
        datasets.forEach(ds => {
          ctx.save();
          ctx.strokeStyle = ds.borderColor || "#2dd4bf";
          ctx.lineWidth = ds.borderWidth || 2;
          if (ds.borderDash && ds.borderDash.length) ctx.setLineDash(ds.borderDash);
          ctx.beginPath();
          ds.data.forEach((v, i) => {
            const x = pad.left + (ds.data.length === 1 ? cw / 2 : (cw * i) / (ds.data.length - 1));
            const y = pad.top + ch - ((Number(v || 0) - minVal) / (maxVal - minVal)) * ch;
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          });
          ctx.stroke();
          ctx.restore();
        });
      }
    };
  }
})();