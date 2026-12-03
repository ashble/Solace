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
      slots.appendChild(slot('appt', ICON_APPT, `${n} Appointment${n === 1 ? '' : 's'}${selected === todayIso ? ' Today' : ''}`));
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

  renderCalendar();
  renderDay();
})();