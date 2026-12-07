(function () {
  const grid = document.getElementById('calGrid');
  if (!grid) return;

  const monthLabel = document.getElementById('calMonth');
  const todayTitle = document.getElementById('todayTitle');
  const todayDate = document.getElementById('todayDate');
  const slots = document.getElementById('todaySlots');

  let byDate = {};
  try {
    byDate = JSON.parse(document.getElementById('scheduleData')?.textContent || '{}') || {};
  } catch (_) { /* no schedule data – calendar still works */ }


  // Preview the mockup with sample data: add ?demo to the URL (e.g. /therapist?demo)
  if (new URLSearchParams(location.search).has('demo')) {
    byDate = {
      '2026-12-03': { appointments: 2, blocks: [{ label: 'Not Available', time: '10:00 - 11:00 AM (Lunch Break)' }] },
      '2026-12-08': { appointments: 1 },
      '2026-12-17': { appointments: 1 },
      '2026-12-25': { appointments: 1, blocked: true }
    };
  }

  const DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const img = src => `<img src="${src}" alt="">`;
  const ICON_APPT = img(slots.dataset.iconAppt);
  const ICON_BLOCK = img(slots.dataset.iconBlock);

  const iso = (y, m, d) => `${y}-${String(m + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  const today = new Date();
  const todayIso = iso(today.getFullYear(), today.getMonth(), today.getDate());

  let view = new Date(today.getFullYear(), today.getMonth(), 1);
  let selected = todayIso;

  /* ----------------------------------------------------------
     Auto-fill appointments from the page itself.
     Any APPROVED row in the Appointments List, plus the Upcoming
     Appointment card, is placed on its date so that it already
     shows on the calendar and in "Today's Schedule".
     (Backend can also send  schedule_by_date[date].items = [{time, client}]  directly.)
     ---------------------------------------------------------- */
  function parseWhen(str) {
    if (!str) return null;
    const t = Date.parse(String(str).replace(/,\s*(\d{1,2}:\d{2})/, ' $1'));
    return isNaN(t) ? null : new Date(t);
  }
  const derived = {};
  function addAppt(when, client) {
    const d = parseWhen(when);
    if (!d) return;
    const key = iso(d.getFullYear(), d.getMonth(), d.getDate());
    const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    const list = (derived[key] = derived[key] || []);
    if (!list.some(a => a.time === time && a.client === client)) list.push({ time, client, sort: d.getTime() });
  }
  document.querySelectorAll('[data-appt]').forEach(el => {
    const status = (el.dataset.status || '').trim().toLowerCase();
    if (status === 'approved') addAppt(el.dataset.when, el.dataset.client || '');
  });
  const upEl = document.querySelector('.upcoming[data-when]');
  if (upEl) addAppt(upEl.dataset.when, upEl.dataset.client || '');

  Object.keys(derived).forEach(key => {
    const info = (byDate[key] = byDate[key] || {});
    const extra = derived[key].sort((a, b) => a.sort - b.sort);
    const have = info.items || [];
    extra.forEach(a => { if (!have.some(h => h.time === a.time && h.client === a.client)) have.push({ time: a.time, client: a.client }); });
    info.items = have;
    info.appointments = Math.max(info.appointments || 0, have.length);
  });

  function renderCalendar() {
    const y = view.getFullYear();
    const m = view.getMonth();
    monthLabel.textContent = view.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
    grid.replaceChildren();

    DOW.forEach(d => {
      const h = document.createElement('div');
      h.className = 'cal-dow';
      h.textContent = d;
      grid.appendChild(h);
    });

    const offset = (new Date(y, m, 1).getDay() + 6) % 7;      // Monday-first
    const start = new Date(y, m, 1 - offset);
    const weeks = Math.ceil((offset + new Date(y, m + 1, 0).getDate()) / 7);

    for (let i = 0; i < weeks * 7; i++) {
      const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
      const key = iso(d.getFullYear(), d.getMonth(), d.getDate());
      const info = byDate[key] || {};

      const cell = document.createElement('button');
      cell.type = 'button';
      cell.className = 'cal-cell';
      cell.dataset.date = key;
      if (d.getMonth() !== m) cell.classList.add('muted');
      if (key === selected) cell.classList.add('selected');
      if (info.blocked) cell.classList.add('blocked');
      if (info.appointments > 0 && d.getMonth() === m) cell.classList.add('has-appt');

      const span = document.createElement('span');
      span.textContent = d.getDate();
      cell.appendChild(span);
      grid.appendChild(cell);
    }
  }

  function slot(cls, icon, html) {
    const el = document.createElement('div');
    el.className = `slot ${cls}`;
    el.innerHTML = icon;
    const text = document.createElement('div');
    text.innerHTML = html;
    el.appendChild(text);
    return el;
  }
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function renderDay() {
    const [y, m, d] = selected.split('-').map(Number);
    const date = new Date(y, m - 1, d);
    const weekday = date.toLocaleDateString('en-US', { weekday: 'long' });
    const rest = date.toLocaleDateString('en-US', { month: 'short', day: '2-digit', year: 'numeric' });

    todayTitle.textContent = selected === todayIso ? "Today's Schedule" : 'Schedule';
    todayDate.textContent = `${weekday} - ${rest}`;
    slots.replaceChildren();

    const info = byDate[selected] || {};
    const n = info.appointments || 0;
    if (n > 0) {
      const lines = (info.items || []).map(a => `<small>${esc(a.time)}${a.client ? ' &middot; ' + esc(a.client) : ''}</small>`).join('');
      slots.appendChild(slot('appt', ICON_APPT, `${n} Appointment${n === 1 ? '' : 's'}${selected === todayIso ? ' Today' : ''}${lines}`));
    }
    (info.blocks || []).forEach(b => {
      slots.appendChild(slot('block', ICON_BLOCK, `${esc(b.label || 'Not Available')}<small>${esc(b.time || '')}</small>`));
    });
    if (!slots.children.length) {
      const p = document.createElement('p');
      p.className = 'slot-empty';
      p.textContent = 'Nothing scheduled.';
      slots.appendChild(p);
    }
  }

  grid.addEventListener('click', e => {
    const cell = e.target.closest('.cal-cell');
    if (!cell) return;
    selected = cell.dataset.date;
    const [y, m] = selected.split('-').map(Number);
    if (m - 1 !== view.getMonth() || y !== view.getFullYear()) view = new Date(y, m - 1, 1);
    renderCalendar();
    renderDay();
  });

  document.getElementById('calPrev').addEventListener('click', () => {
    view = new Date(view.getFullYear(), view.getMonth() - 1, 1);
    renderCalendar();
  });
  document.getElementById('calNext').addEventListener('click', () => {
    view = new Date(view.getFullYear(), view.getMonth() + 1, 1);
    renderCalendar();
  });


  /* ==========================================================
     EDIT SCHEDULE POP-UP
     Opens ONLY when the pencil button is pressed.
     Lets the therapist add custom entries (Not Available / Appointment)
     for any date, delete them, and write notes.
     ========================================================== */
  const modal = document.getElementById('schedModal');
  const editBtn = document.getElementById('editScheduleBtn');
  if (modal && editBtn) {
    const form = document.getElementById('schedForm');
    const dateInput = document.getElementById('schedDate');
    const timesEl = document.getElementById('schedTimes');
    const notesEl = document.getElementById('schedNotes');
    const countEl = document.getElementById('schedCount');
    const errorEl = document.getElementById('schedError');
    const titleEl = document.getElementById('schedTitle');
    const saveBtn = document.getElementById('schedSave');
    const addStart = document.getElementById('addStart');
    const addEnd = document.getElementById('addEnd');
    const addType = document.getElementById('addType');
    const addLabel = document.getElementById('addLabel');

    let draft = {};          // working copy of every date touched while the pop-up is open
    let current = selected;  // date being edited
    const changed = new Set();

    const fmt12 = hhmm => {
      const [h, m] = hhmm.split(':').map(Number);
      return `${((h + 11) % 12) + 1}:${String(m).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`;
    };
    const entry = d => (draft[d] = draft[d] || JSON.parse(JSON.stringify(byDate[d] || {})));

    function stashNotes() {
      const e = entry(current);
      if ((e.notes || '') !== notesEl.value) { e.notes = notesEl.value; changed.add(current); }
    }

    // Rows shown in the pop-up: appointments first (read-only unless you added them), then Not Available blocks
    function rows(e) {
      return [].concat(
        (e.items || []).map((x, i) => ({ kind: 'items', i, range: x.time || '', sub: x.client || 'Appointment', removable: !!x.custom })),
        (e.blocks || []).map((x, i) => ({ kind: 'blocks', i, range: x.range || x.time || '', sub: x.reason || x.label || 'Not Available', removable: true }))
      );
    }

    function renderTimes() {
      timesEl.replaceChildren();
      const list = rows(entry(current));
      if (!list.length) {
        const li = document.createElement('li');
        li.innerHTML = '<p class="sched-none">Nothing scheduled for this day yet.</p>';
        timesEl.appendChild(li);
        return;
      }
      list.forEach(r => {
        const li = document.createElement('li');
        li.className = 'sched-time';
        li.innerHTML =
          `<img src="${esc(timesEl.dataset.iconDot)}" alt="">` +
          `<div class="sched-time-text">${esc(r.range)}<small>${esc(r.sub)}</small></div>` +
          (r.removable
            ? `<button type="button" class="sched-del" data-kind="${r.kind}" data-i="${r.i}" aria-label="Remove this time">` +
              `<img src="${esc(timesEl.dataset.iconDel)}" alt=""></button>`
            : '');
        timesEl.appendChild(li);
      });
    }

    function loadDate(d) {
      current = d;
      const e = entry(d);
      notesEl.value = e.notes || '';
      countEl.textContent = notesEl.value.length;
      errorEl.textContent = '';
      renderTimes();
    }

    function open() {
      draft = {};
      changed.clear();
      addStart.value = addEnd.value = addLabel.value = '';
      addType.value = 'block';
      dateInput.value = selected;
      titleEl.textContent = selected === todayIso ? "Edit Today's Schedule" : 'Edit Schedule';
      loadDate(selected);
      modal.showModal();
    }
    const close = () => modal.close();

    editBtn.addEventListener('click', open);
    document.getElementById('schedClose').addEventListener('click', close);
    document.getElementById('schedCancel').addEventListener('click', close);
    modal.addEventListener('click', e => { if (e.target === modal) close(); });   // dimmed backdrop

    dateInput.addEventListener('change', () => {
      if (!dateInput.value) { dateInput.value = current; return; }
      stashNotes();
      loadDate(dateInput.value);
    });
    notesEl.addEventListener('input', () => { countEl.textContent = notesEl.value.length; });

    timesEl.addEventListener('click', e => {
      const btn = e.target.closest('.sched-del');
      if (!btn) return;
      const en = entry(current);
      en[btn.dataset.kind].splice(Number(btn.dataset.i), 1);
      if (btn.dataset.kind === 'items') en.appointments = en.items.length;
      changed.add(current);
      renderTimes();
    });

    // ---- add a custom entry ----
    function addEntry() {
      errorEl.textContent = '';
      if (!addStart.value || !addEnd.value) { errorEl.textContent = 'Choose a start and an end time.'; return; }
      if (addEnd.value <= addStart.value) { errorEl.textContent = 'The end time must be after the start time.'; return; }
      const label = addLabel.value.trim();
      const range = `${fmt12(addStart.value)} - ${fmt12(addEnd.value)}`;
      const en = entry(current);

      if (addType.value === 'appointment') {
        (en.items = en.items || []).push({ time: range, client: label || 'Appointment', custom: true });
        en.appointments = Math.max(en.appointments || 0, 0) + 1;
      } else {
        (en.blocks = en.blocks || []).push({
          label: 'Not Available',
          reason: label || 'Not Available',
          range,
          time: label ? `${range} (${label})` : range
        });
      }
      changed.add(current);
      addStart.value = addEnd.value = addLabel.value = '';
      renderTimes();
    }
    document.getElementById('addTime').addEventListener('click', addEntry);
    // Enter inside the add fields adds the entry instead of submitting the whole form
    [addStart, addEnd, addLabel].forEach(el => el.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); addEntry(); }
    }));

    form.addEventListener('submit', async ev => {
      ev.preventDefault();
      stashNotes();

      // a filled-in but not-yet-added time? add it so it isn't lost
      if (addStart.value && addEnd.value) addEntry();
      if (errorEl.textContent) return;

      const payload = {};
      changed.forEach(d => {
        payload[d] = {
          blocks: draft[d].blocks || [],
          appointments: (draft[d].items || []).filter(x => x.custom),
          notes: draft[d].notes || ''
        };
      });

      const url = form.dataset.saveUrl;
      if (url && changed.size) {
        saveBtn.disabled = true;
        try {
          const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ schedule: payload })
          });
          if (!res.ok) throw new Error(res.status);
        } catch (_) {
          errorEl.textContent = 'Could not save your changes. Please try again.';
          saveBtn.disabled = false;
          return;
        }
        saveBtn.disabled = false;
      }

      changed.forEach(d => { byDate[d] = draft[d]; });
      selected = dateInput.value || selected;
      const [y, m] = selected.split('-').map(Number);
      view = new Date(y, m - 1, 1);
      renderCalendar();
      renderDay();
      close();
    });
  }

  renderCalendar();
  renderDay();
})();