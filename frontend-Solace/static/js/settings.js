(() => {
  const form = document.getElementById("settings-form");
  if (!form) return;

  const toast = document.getElementById("st-toast");
  let toastTimer;

  const showToast = (message, isError = false) => {
    if (!toast) return;
    toast.textContent = message;
    toast.classList.toggle("is-error", Boolean(isError));
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.hidden = true;
      toast.classList.remove("is-error");
    }, 3000);
  };

  const getCsrfHeaders = async (extra = {}) => {
    if (window.solaceCsrfHeaders) return window.solaceCsrfHeaders(extra);
    const res = await fetch("/api/csrf", { credentials: "same-origin" });
    const data = await res.json();
    if (!res.ok || !data.csrf_token) throw new Error("Could not prepare a secure request.");
    return { ...extra, "X-CSRF-Token": data.csrf_token };
  };

  // ---------- Custom dropdowns ----------
  const dropdowns = document.querySelectorAll(".st-dropdown");

  const closeAll = (except) => {
    dropdowns.forEach((dd) => {
      if (dd === except) return;
      dd.querySelector(".st-dd-list").hidden = true;
      dd.querySelector(".st-dd-btn").setAttribute("aria-expanded", "false");
    });
  };

  dropdowns.forEach((dd) => {
    const btn = dd.querySelector(".st-dd-btn");
    const list = dd.querySelector(".st-dd-list");
    const input = dd.querySelector("input[type=hidden]");
    const label = dd.querySelector(".st-dd-value");
    const options = [...list.querySelectorAll("[role=option]")];
    let active = -1;

    const setActive = (i) => {
      if (!options.length) return;
      active = (i + options.length) % options.length;
      options.forEach((o, n) => o.classList.toggle("is-active", n === active));
      options[active].scrollIntoView({ block: "nearest" });
    };

    const open = () => {
      closeAll(dd);
      list.hidden = false;
      btn.setAttribute("aria-expanded", "true");
      setActive(Math.max(0, options.findIndex((o) => o.getAttribute("aria-selected") === "true")));
    };

    const close = (focusBtn = false) => {
      list.hidden = true;
      btn.setAttribute("aria-expanded", "false");
      options.forEach((o) => o.classList.remove("is-active"));
      if (focusBtn) btn.focus();
    };

    const select = (opt) => {
      options.forEach((o) => o.setAttribute("aria-selected", String(o === opt)));
      input.value = opt.dataset.value;
      label.textContent = opt.textContent;
      label.classList.remove("is-placeholder");
    };

    btn.addEventListener("click", () => (list.hidden ? open() : close()));

    options.forEach((opt) => {
      opt.addEventListener("click", () => {
        select(opt);
        close(true);
      });
      opt.addEventListener("mousemove", () => setActive(options.indexOf(opt)));
    });

    btn.addEventListener("keydown", (e) => {
      const isOpen = !list.hidden;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!isOpen) open();
        else setActive(active + (e.key === "ArrowDown" ? 1 : -1));
      } else if ((e.key === "Enter" || e.key === " ") && isOpen) {
        e.preventDefault();
        if (active >= 0 && options[active]) select(options[active]);
        close(true);
      } else if (e.key === "Escape" && isOpen) {
        e.preventDefault();
        close(true);
      } else if (e.key === "Tab") {
        close();
      }
    });

    // Cancel restores the saved/default choice
    form.addEventListener("reset", () => {
      const def = options.find((o) => o.dataset.value === dd.dataset.default);
      if (def) {
        select(def);
      } else {
        options.forEach((o) => o.setAttribute("aria-selected", "false"));
        input.value = "";
        label.textContent = btn.dataset.placeholder || "";
        label.classList.add("is-placeholder");
      }
      close();
    });
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".st-dropdown")) closeAll();
  });

  // ---------- Therapist-only: credentials upload + working hours ----------
  const verifyLink = document.getElementById("verify-link");
  const credentials = document.getElementById("credentials");
  if (verifyLink && credentials) {
    credentials.addEventListener("change", () => {
      verifyLink.textContent = credentials.files[0]?.name || verifyLink.dataset.default || "Verify credentials";
    });
    form.addEventListener("reset", () => {
      verifyLink.textContent = verifyLink.dataset.default || "Verify credentials";
    });
  }

  let savedDays = [];
  let savedMirror = "-";
  let hoursChanged = false;
  const editBtn = document.getElementById("edit-hours");
  if (editBtn) {
    const editor = document.getElementById("hours-editor");
    const summary = document.getElementById("hours-summary");
    const mirror = document.getElementById("availability-summary");
    const start = document.getElementById("hours-start");
    const end = document.getElementById("hours-end");
    const daysHidden = document.getElementById("working-days");
    const hoursHidden = document.getElementById("working-hours");
    const chips = [...document.querySelectorAll(".st-day")];
    const ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    savedDays = (daysHidden.value || "Mon,Tue,Wed,Thu,Fri").split(",").filter(Boolean);
    savedMirror = mirror.value || "-";

    const fmtTime = (t) => t.replace(/^0/, "");

    // [0,1,2,4] -> "Mon–Wed, Fri"   (runs of 3+ become a range)
    const fmtDays = (days) => {
      const idx = days.map((d) => ORDER.indexOf(d)).filter((n) => n >= 0).sort((a, b) => a - b);
      const parts = [];
      let i = 0;
      while (i < idx.length) {
        let j = i;
        while (j + 1 < idx.length && idx[j + 1] === idx[j] + 1) j++;
        if (j - i >= 2) parts.push(`${ORDER[idx[i]]}–${ORDER[idx[j]]}`);
        else for (let k = i; k <= j; k++) parts.push(ORDER[idx[k]]);
        i = j + 1;
      }
      return parts.join(", ");
    };

    const update = (mirrorToField) => {
      const days = chips.filter((c) => c.classList.contains("is-on")).map((c) => c.dataset.day);
      daysHidden.value = days.join(",");
      hoursHidden.value = `${start.value}-${end.value}`;
      const text = days.length && start.value && end.value
        ? `${fmtDays(days)} · ${fmtTime(start.value)}–${fmtTime(end.value)}`
        : "No hours set";
      summary.textContent = text;
      if (mirrorToField) mirror.value = text;
    };

    const setOpen = (open) => {
      editor.hidden = !open;
      editBtn.setAttribute("aria-expanded", String(open));
      editBtn.textContent = open ? "Close" : "Edit hours";
    };

    editBtn.addEventListener("click", () => setOpen(editor.hidden));
    document.getElementById("hours-done").addEventListener("click", () => {
      if (end.value && start.value && end.value <= start.value) {
        showToast("End time must be after start time", true);
        return;
      }
      hoursChanged = true;
      update(true);
      setOpen(false);
      showToast("Hours updated — click Save Changes to apply");
    });

    chips.forEach((chip) =>
      chip.addEventListener("click", () => {
        const on = chip.classList.toggle("is-on");
        chip.setAttribute("aria-pressed", String(on));
        hoursChanged = true;
        update(false);
      })
    );
    [start, end].forEach((el) =>
      el.addEventListener("input", () => {
        hoursChanged = true;
        update(false);
      })
    );

    form.addEventListener("reset", () => {
      chips.forEach((c) => {
        const on = savedDays.includes(c.dataset.day);
        c.classList.toggle("is-on", on);
        c.setAttribute("aria-pressed", String(on));
      });
      hoursChanged = false;
      setTimeout(() => {
        update(false);
        mirror.value = savedMirror;
        setOpen(false);
      }, 0);
    });
  }

  // ---------- Save Settings to Backend ----------
  const syncSavedDefaults = (savedData) => {
    form.querySelectorAll("input, textarea").forEach((el) => {
      if (el.type === "checkbox" || el.type === "radio") {
        el.defaultChecked = el.checked;
      } else if (el.type !== "file") {
        el.defaultValue = el.value;
      }
    });
    dropdowns.forEach((dd) => {
      const hidden = dd.querySelector("input[type=hidden]");
      if (hidden) dd.dataset.default = hidden.value;
    });
    if (editBtn) {
      const daysHidden = document.getElementById("working-days");
      const mirror = document.getElementById("availability-summary");
      if (daysHidden) savedDays = daysHidden.value.split(",").filter(Boolean);
      if (savedData && typeof savedData.availability_summary === "string" && mirror) {
        mirror.value = savedData.availability_summary;
        mirror.defaultValue = savedData.availability_summary;
      }
      if (mirror) savedMirror = mirror.value;
      hoursChanged = false;
    }
    if (credentials && verifyLink && credentials.files.length) {
      verifyLink.dataset.default = credentials.files[0].name;
      verifyLink.textContent = credentials.files[0].name;
      credentials.value = "";
    }
    // Update topbar user pill name if present
    const fullName = form.querySelector('input[name="full_name"]')?.value?.trim();
    const pillSpan = document.querySelector(".topbar .user-pill > span:last-child");
    if (fullName && pillSpan) {
      const small = pillSpan.querySelector("small");
      pillSpan.textContent = fullName;
      if (small) pillSpan.appendChild(small);
    }
  };

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const role = form.dataset.role || "client";
    const submitBtn = form.querySelector('button[type="submit"]');
    if (submitBtn) submitBtn.disabled = true;

    try {
      const hasFile = Boolean(credentials && credentials.files && credentials.files.length > 0);
      let res;

      if (hasFile) {
        const fd = new FormData(form);
        form.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
          fd.set(cb.name, cb.checked ? "true" : "false");
        });
        fd.set("sync_availability", hoursChanged ? "true" : "false");
        const headers = await getCsrfHeaders();
        res = await fetch(`/api/profile/${encodeURIComponent(role)}`, {
          method: "PUT",
          credentials: "same-origin",
          headers,
          body: fd,
        });
      } else {
        const payload = {};
        const fd = new FormData(form);
        for (const [key, val] of fd.entries()) {
          if (val instanceof File) continue;
          payload[key] = val;
        }
        form.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
          payload[cb.name] = cb.checked;
        });
        if (hoursChanged) payload.sync_availability = true;

        const headers = await getCsrfHeaders({ "Content-Type": "application/json" });
        res = await fetch(`/api/profile/${encodeURIComponent(role)}`, {
          method: "PUT",
          credentials: "same-origin",
          headers,
          body: JSON.stringify(payload),
        });
      }

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || "Could not save settings.");
      }

      syncSavedDefaults(data);
      showToast("Settings saved");
    } catch (err) {
      showToast(err.message || "Could not save settings.", true);
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });

  form.addEventListener("reset", () => {
    showToast("Changes discarded");
  });

  // ---------- Change Password modal ----------
  const pwLink = document.getElementById("change-pw-link");
  const pwDialog = document.getElementById("change-pw-dialog");
  const pwForm = document.getElementById("change-pw-form");
  const pwErr = document.getElementById("change-pw-error");
  const closePw = document.getElementById("close-pw-dialog");
  const cancelPw = document.getElementById("cancel-pw-dialog");

  if (pwLink && pwDialog && pwForm) {
    const closeDialog = () => {
      pwDialog.close();
      pwForm.reset();
      if (pwErr) pwErr.textContent = "";
    };
    pwLink.addEventListener("click", (e) => {
      e.preventDefault();
      if (pwErr) pwErr.textContent = "";
      pwDialog.showModal();
    });
    closePw?.addEventListener("click", closeDialog);
    cancelPw?.addEventListener("click", closeDialog);

    pwForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (pwErr) pwErr.textContent = "";
      const cur = pwForm.current_password.value;
      const next = pwForm.new_password.value;
      const confirm = pwForm.confirm_password.value;

      if (!cur) {
        pwErr.textContent = "Enter your current password.";
        return;
      }
      if (next.length < 8) {
        pwErr.textContent = "New password must be at least 8 characters.";
        return;
      }
      if (next !== confirm) {
        pwErr.textContent = "New passwords don't match.";
        return;
      }

      const btn = pwForm.querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;
      try {
        const headers = await getCsrfHeaders({ "Content-Type": "application/json" });
        const res = await fetch("/api/auth/change-password", {
          method: "POST",
          credentials: "same-origin",
          headers,
          body: JSON.stringify({ current_password: cur, new_password: next }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || "Could not update password.");
        closeDialog();
        showToast("Password updated");
      } catch (err) {
        if (pwErr) pwErr.textContent = err.message || "Could not update password.";
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }

  // ---------- Sign out & Delete account ----------
  const signoutLink = document.getElementById("signout-link");
  if (signoutLink) {
    signoutLink.addEventListener("click", async (e) => {
      e.preventDefault();
      if (!window.confirm("Sign out of Solace?")) return;
      try {
        const headers = await getCsrfHeaders();
        await fetch("/api/auth/logout", {
          method: "POST",
          credentials: "same-origin",
          headers,
        });
      } catch (_) {
        // Fallback to GET /logout if fetch fails
      }
      showToast("Signed out");
      setTimeout(() => {
        window.location.href = "/";
      }, 400);
    });
  }

  const deleteAccountLink = document.getElementById("delete-account");
  if (deleteAccountLink) {
    deleteAccountLink.addEventListener("click", async (e) => {
      e.preventDefault();
      if (!window.confirm("Delete your account? This can't be undone.")) return;
      try {
        const headers = await getCsrfHeaders();
        const res = await fetch("/api/auth/account", {
          method: "DELETE",
          credentials: "same-origin",
          headers,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || "Could not delete account.");
        showToast("Account deleted");
        setTimeout(() => {
          window.location.href = data.redirect || "/";
        }, 600);
      } catch (err) {
        showToast(err.message || "Could not delete account.", true);
      }
    });
  }
})();
