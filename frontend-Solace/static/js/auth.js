(() => {
  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

  // ---------- helpers ----------
  const setError = (input, message) => {
    const field = input.closest(".field");
    const out = field.querySelector(".error");
    field.classList.toggle("invalid", Boolean(message));
    if (message) field.classList.remove("valid");
    out.textContent = message || "";
    return !message;
  };

  const setFormMessage = (message, isSuccess = false) => {
    const box = document.getElementById("auth-error");
    if (!box) return;
    box.textContent = message || "";
    box.style.color = isSuccess ? "#1f6f4a" : "";
  };

  const clearOnInput = (form) => {
    form.addEventListener("input", (e) => {
      if (e.target.matches("input") && e.target.id !== "confirm") {
        setError(e.target, "");
      }
      setFormMessage("");
    });
  };

  const csrfHeaders = async (extra = {}) => {
    const res = await fetch("/api/csrf", { credentials: "same-origin" });
    const data = await res.json();
    if (!res.ok || !data.csrf_token) {
      throw new Error("Could not prepare a secure request.");
    }
    return { ...extra, "X-CSRF-Token": data.csrf_token };
  };

  // ---------- show / hide password ----------
  document.querySelectorAll(".toggle-pw").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = btn.previousElementSibling;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
    });
  });

  // ---------- login ----------
  const loginForm = document.getElementById("login-form");
  if (loginForm) {
    clearOnInput(loginForm);
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      setFormMessage("");
      const email = loginForm.email;
      const password = loginForm.password;

      const ok = [
        setError(email, !email.value.trim() ? "Enter your email." :
                        !EMAIL_RE.test(email.value) ? "Enter a valid email address." : ""),
        setError(password, !password.value ? "Enter your password." : ""),
      ].every(Boolean);

      if (!ok) return;

      const totpInput = document.getElementById("totpCode");
      const totpField = document.getElementById("totpField");
      const submitBtn = loginForm.querySelector('button[type="submit"]');
      if (submitBtn) submitBtn.disabled = true;
      try {
        const headers = await csrfHeaders({ "Content-Type": "application/json" });
        const bodyPayload = {
          email: email.value.trim(),
          password: password.value,
        };
        if (totpInput && totpInput.value.trim()) {
          bodyPayload.totp_code = totpInput.value.trim();
        }
        const res = await fetch("/api/auth/login", {
          method: "POST",
          credentials: "same-origin",
          headers,
          body: JSON.stringify(bodyPayload),
        });
        const data = await res.json();
        if (!res.ok) {
          if (data.requires_2fa && totpField) {
            totpField.hidden = false;
            totpInput?.focus();
          }
          setFormMessage(data.error || "Sign in failed. Please check your credentials.");
          return;
        }
        window.location.href = data.redirect || "/client";
      } catch (err) {
        setFormMessage(err.message || "Could not sign in. Please try again.");
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  // ---------- register ----------
  const regForm = document.getElementById("register-form");
  if (regForm) {
    clearOnInput(regForm);

    const tabs = document.querySelectorAll(".tab");
    const roleInput = document.getElementById("role");
    const clientBlock = document.querySelector(".client-only");
    const anonCheckbox = document.getElementById("anonymous");
    const fullnameInput = document.getElementById("fullname");
    const therapistBlock = document.querySelector(".therapist-only");
    const license = document.getElementById("license");
    const fileInput = document.getElementById("credentials");
    const fileName = document.getElementById("credentials-name");
    const pwInput = document.getElementById("password");
    const confirmInput = document.getElementById("confirm");
    const confirmMatch = document.getElementById("confirm-match");

    const updateAnonymousState = () => {
      if (!anonCheckbox || !fullnameInput) return;
      const isAnon = roleInput.value === "client" && anonCheckbox.checked;
      fullnameInput.disabled = isAnon;
      fullnameInput.required = !isAnon;
      fullnameInput.placeholder = isAnon ? "Auto-assigned (e.g. anonymous#1)" : "Jane Doe";
      if (isAnon) {
        fullnameInput.value = "";
        setError(fullnameInput, "");
      }
    };

    const updateConfirmState = () => {
      if (!confirmInput || !pwInput) return false;
      const field = confirmInput.closest(".field");
      const val = confirmInput.value;
      if (!val) {
        field.classList.remove("valid", "invalid");
        field.querySelector(".error").textContent = "";
        if (confirmMatch) confirmMatch.textContent = "";
        return false;
      }
      const matches = val === pwInput.value;
      field.classList.toggle("valid", matches);
      field.classList.toggle("invalid", !matches);
      field.querySelector(".error").textContent = matches ? "" : "Passwords don't match.";
      if (confirmMatch) confirmMatch.textContent = matches ? "Passwords match." : "";
      return matches;
    };

    pwInput?.addEventListener("input", () => {
      if (confirmInput && confirmInput.value) updateConfirmState();
    });
    confirmInput?.addEventListener("input", updateConfirmState);
    anonCheckbox?.addEventListener("change", updateAnonymousState);

    const setRole = (role) => {
      roleInput.value = role;
      const isTherapist = role === "therapist";
      therapistBlock.hidden = !isTherapist;
      if (clientBlock) clientBlock.hidden = isTherapist;
      if (isTherapist && anonCheckbox) anonCheckbox.checked = false;
      license.required = isTherapist;
      tabs.forEach((t) => {
        const active = t.dataset.role === role;
        t.classList.toggle("active", active);
        t.setAttribute("aria-selected", active);
      });
      if (!isTherapist) {
        setError(license, "");
        setError(fileInput, "");
      }
      updateAnonymousState();
    };

    tabs.forEach((t) => t.addEventListener("click", () => setRole(t.dataset.role)));

    fileInput.addEventListener("change", () => {
      fileName.textContent = fileInput.files[0]?.name || "Verify your credentials";
      setError(fileInput, "");
    });

    regForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      setFormMessage("");
      const f = regForm;
      const isTherapist = roleInput.value === "therapist";
      const isAnonymous = !isTherapist && Boolean(anonCheckbox?.checked);

      const checks = [
        isAnonymous ? true : setError(f.fullname, f.fullname.value.trim() ? "" : "Enter your full name."),
        setError(f.email, !f.email.value.trim() ? "Enter your email." :
                          !EMAIL_RE.test(f.email.value) ? "Enter a valid email address." : ""),
        setError(f.password, f.password.value.length < 8 ? "Use at least 8 characters." : ""),
        confirmInput.value ? updateConfirmState() : setError(f.confirm, "Confirm your password."),
        setError(f.terms, f.terms.checked ? "" : "Agree to the Terms and Privacy Policy to continue."),
      ];

      if (isTherapist) {
        checks.push(
          setError(f.license, f.license.value.trim() ? "" : "Enter your license number."),
          setError(fileInput, fileInput.files.length ? "" : "Upload a document to verify your credentials.")
        );
      }

      if (!checks.every(Boolean)) return;

      const submitBtn = regForm.querySelector('button[type="submit"]');
      if (submitBtn) submitBtn.disabled = true;
      try {
        const formData = new FormData();
        formData.append("role", roleInput.value);
        if (isAnonymous) {
          formData.append("anonymous", "true");
        } else {
          formData.append("fullname", f.fullname.value.trim());
        }
        formData.append("email", f.email.value.trim());
        formData.append("password", f.password.value);
        if (isTherapist) {
          formData.append("license", f.license.value.trim());
          if (f.specialization && f.specialization.value.trim()) {
            formData.append("specialization", f.specialization.value.trim());
          }
          if (fileInput.files[0]) {
            formData.append("credentials", fileInput.files[0]);
          }
        }

        const headers = await csrfHeaders();
        const res = await fetch("/api/auth/register", {
          method: "POST",
          credentials: "same-origin",
          headers,
          body: formData,
        });
        const data = await res.json();
        if (!res.ok) {
          setFormMessage(data.error || "Registration failed. Please try again.");
          return;
        }
        if (data.pending_verification) {
          setFormMessage(data.message || "Registration submitted! Redirecting to sign in...", true);
          window.setTimeout(() => {
            window.location.href = data.redirect || "/login";
          }, 1500);
          return;
        }
        window.location.href = data.redirect || "/client";
      } catch (err) {
        setFormMessage(err.message || "Could not create account. Please try again.");
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }
})();
