(() => {
  "use strict";
  const prefix = document.querySelector('meta[name="apex-prefix"]')?.content || "";
  const form = document.getElementById("loginForm");
  const err = document.getElementById("loginError");
  const btn = document.getElementById("loginBtn");
  const enrol = document.getElementById("enrolPanel");
  if (!form) return;
  function show(msg) {
    err.textContent = msg;
    err.classList.add("show");
  }
  async function csrf() {
    const r = await fetch(prefix + "/api/auth/csrf", { credentials: "same-origin", cache: "no-store" });
    if (!r.ok) throw new Error("Challenge failed");
    const d = await r.json();
    return d.csrf;
  }
  function showEnrolment(e) {
    form.hidden = true;
    enrol.hidden = false;
    document.getElementById("enrolQr").src = "data:image/svg+xml;base64," + e.qr_svg_base64;
    document.getElementById("enrolKey").textContent = e.manual_key || "";
    document.getElementById("enrolCode").focus();
  }
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.classList.remove("show");
    btn.disabled = true;
    try {
      const token = await csrf();
      const body = {
        username: form.username.value.trim(),
        password: form.password.value,
        totp: form.totp.value.trim(),
        csrf: token
      };
      const r = await fetch(prefix + "/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
        body: JSON.stringify(body)
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        show(d.error === "RATE_LIMITED"
          ? "Too many attempts. Wait 15 minutes and try again."
          : "Sign-in was rejected. Check your username, password and authenticator code.");
        return;
      }
      if (d.enroll && d.enroll.qr_svg_base64 && enrol) { showEnrolment(d.enroll); return; }
      window.location.replace(prefix + "/");
    } catch (_) {
      show("Sign-in is temporarily unavailable.");
    } finally {
      btn.disabled = false;
      form.password.value = "";
      form.totp.value = "";
    }
  });
  if (enrol) {
    document.getElementById("enrolSkip").addEventListener("click", () => window.location.replace(prefix + "/"));
    document.getElementById("enrolForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      err.classList.remove("show");
      const cbtn = document.getElementById("enrolConfirm");
      const input = document.getElementById("enrolCode");
      cbtn.disabled = true;
      try {
        const token = await csrf();
        const r = await fetch(prefix + "/api/auth/totp/confirm", {
          method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
          body: JSON.stringify({ code: input.value.trim(), csrf: token })
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
          show(d.error === "ENROLMENT_EXPIRED" ? "This setup code expired. Sign in again to get a new QR code."
             : "That code did not match. Wait for the next code in your app and try again.");
          return;
        }
        document.getElementById("enrolQr").removeAttribute("src");
        document.getElementById("enrolKey").textContent = "";
        enrol.querySelector(".enrol-done").hidden = false;
        document.getElementById("enrolForm").hidden = true;
        setTimeout(() => window.location.replace(prefix + "/"), 1800);
      } catch (_) {
        show("Could not confirm right now. Try again.");
      } finally {
        cbtn.disabled = false;
        input.value = "";
      }
    });
  }
})();
