(function () {
  "use strict";

  const FA_AR_DIGITS = {
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
  };

  function toEnDigits(str) {
    return String(str || "").replace(/[۰-۹٠-٩]/g, (d) => FA_AR_DIGITS[d] || d);
  }

  function formatMoneyValue(raw, allowNegative) {
    const s = toEnDigits(raw).replace(/[−–]/g, "-");
    const isNeg = allowNegative && s.trim().startsWith("-");
    const digits = s.replace(/[^\d]/g, "");
    if (!digits) return isNeg ? "-" : "";
    const formatted = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return isNeg ? `-${formatted}` : formatted;
  }

  function showToast(level, title) {
    if (typeof Swal === "undefined") return;
    const iconMap = {
      success: "success",
      error: "error",
      warning: "warning",
      info: "info",
      debug: "info",
    };
    Swal.fire({
      toast: true,
      position: "top-start",
      icon: iconMap[level] || "info",
      title: title,
      showConfirmButton: false,
      timer: 4000,
      timerProgressBar: true,
    });
  }

  window.HamzadUI = {
    toEnDigits,
    formatMoneyValue,
    toast: showToast,
  };

  document.addEventListener("DOMContentLoaded", function () {
    // ۱. راه‌اندازی تقویم جلالی
    if (typeof jalaliDatepicker !== "undefined") {
      jalaliDatepicker.startWatch({
        time: false,
        hasSecond: false,
        zIndex: 99999,
        autoHide: true,
        autoShow: true,
        separatorChars: { date: "/" },
        persianDigit: false,
      });
    }

    // ۲. فرمت زندهٔ جداکننده هزارگان روی فیلدهای مبلغ
    document.addEventListener("input", function (e) {
      const el = e.target;
      if (!el.classList || !el.classList.contains("js-money-input")) return;
      const allowNeg = el.dataset.allowNegative === "true";
      el.value = formatMoneyValue(el.value, allowNeg);
    });

    // ۳. نرمال‌سازی ارقام فارسی/عربی پیش از ارسال فرم
    document.addEventListener("submit", function (e) {
      const form = e.target;
      if (!form || form.tagName !== "FORM") return;
      form.querySelectorAll(".jalali-date-picker").forEach((inp) => {
        inp.value = toEnDigits(inp.value).trim();
      });
      form.querySelectorAll(".js-money-input").forEach((inp) => {
        inp.value = toEnDigits(inp.value).trim();
      });
    });

    // ۴. تأیید حذف / لغو POST سراسری با SweetAlert2
    document.addEventListener("click", function (e) {
      const btn = e.target.closest(".js-confirm-delete");
      if (!btn) return;
      e.preventDefault();

      const actionUrl = btn.dataset.url || btn.getAttribute("href");
      if (!actionUrl || actionUrl === "#") return;

      const title = btn.dataset.title || "آیا از حذف مطمئن هستید؟";
      const text = btn.dataset.text || "این عملیات قابل بازگشت نیست.";
      const confirmText = btn.dataset.confirmText || "بله، حذف شود";

      const submitDelete = () => {
        const form = document.getElementById("global-delete-form");
        if (!form) return;
        form.action = actionUrl;
        form.submit();
      };

      if (typeof Swal === "undefined") {
        if (window.confirm(`${title}\n${text}`)) submitDelete();
        return;
      }

      Swal.fire({
        title: title,
        text: text,
        icon: "warning",
        showCancelButton: true,
        confirmButtonColor: "#dc3545",
        cancelButtonColor: "#335c67",
        confirmButtonText: confirmText,
        cancelButtonText: "انصراف",
      }).then((result) => {
        if (result.isConfirmed) submitDelete();
      });
    });

    // ۵. نمایش خودکار پیام‌های جنگو به شکل Toast
    const msgBox = document.getElementById("django-messages-data");
    if (msgBox) {
      msgBox.querySelectorAll("div[data-text]").forEach((node) => {
        showToast(node.dataset.level, node.dataset.text);
      });
    }
  });
})();