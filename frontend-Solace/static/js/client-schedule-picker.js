/**
 * Shared client scheduling helpers for 15-minute From/To time-range selection
 * in Asia/Manila time, calendar availability rendering, and booking submission.
 */
(function (global) {
  'use strict';

  var MANILA_TZ = 'Asia/Manila';
  var MAX_DURATION_MINS = 240;

  function toIsoDate(date) {
    var y = date.getFullYear();
    var m = String(date.getMonth() + 1).padStart(2, '0');
    var d = String(date.getDate()).padStart(2, '0');
    return y + '-' + m + '-' + d;
  }

  function formatDateLong(date) {
    return date.toLocaleDateString('en-US', {
      month: 'long',
      day: 'numeric',
      year: 'numeric',
    });
  }

  function formatMonthTitle(year, month) {
    return new Date(year, month, 1).toLocaleDateString('en-US', {
      month: 'long',
      year: 'numeric',
    });
  }

  function sameDay(a, b) {
    return (
      a.getFullYear() === b.getFullYear() &&
      a.getMonth() === b.getMonth() &&
      a.getDate() === b.getDate()
    );
  }

  function getManilaNowParts() {
    var parts = {};
    var fmt = new Intl.DateTimeFormat('en-CA', {
      timeZone: MANILA_TZ,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
    fmt.formatToParts(new Date()).forEach(function (p) {
      if (p.type !== 'literal') parts[p.type] = p.value;
    });
    var hour = parseInt(parts.hour, 10);
    if (hour === 24) hour = 0;
    return {
      isoDate: parts.year + '-' + parts.month + '-' + parts.day,
      minutes: hour * 60 + parseInt(parts.minute, 10),
    };
  }

  function parseHHMM(hhmm) {
    if (hhmm === '24:00') return 1440;
    var m = String(hhmm || '').match(/^(\d{2}):(\d{2})$/);
    if (!m) return null;
    return parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
  }

  function minutesToLabel(totalMins) {
    var m = ((totalMins % 1440) + 1440) % 1440;
    var h24 = Math.floor(m / 60);
    var min = m % 60;
    var mer = h24 >= 12 ? 'PM' : 'AM';
    var h12 = h24 % 12 === 0 ? 12 : h24 % 12;
    return h12 + ':' + String(min).padStart(2, '0') + ' ' + mer;
  }

  function minutesToIsoDateTime(dateObj, totalMins) {
    var h24 = Math.floor(totalMins / 60);
    var min = totalMins % 60;
    return (
      toIsoDate(dateObj) +
      'T' +
      String(h24).padStart(2, '0') +
      ':' +
      String(min).padStart(2, '0') +
      ':00+08:00'
    );
  }

  function formatDuration(mins) {
    if (!mins || mins <= 0) return '—';
    var hrs = Math.floor(mins / 60);
    var rem = mins % 60;
    if (hrs && rem) return hrs + (hrs === 1 ? ' hr ' : ' hrs ') + rem + ' mins';
    if (hrs) return hrs + (hrs === 1 ? ' hour' : ' hours');
    return rem + ' mins';
  }

  function subtractInterval(intervals, cutStart, cutEnd) {
    var next = [];
    intervals.forEach(function (iv) {
      if (cutEnd <= iv[0] || cutStart >= iv[1]) {
        next.push(iv);
      } else {
        if (iv[0] < cutStart) next.push([iv[0], cutStart]);
        if (cutEnd < iv[1]) next.push([cutEnd, iv[1]]);
      }
    });
    return next;
  }

  /**
   * Compute sorted free intervals [[startMin, endMin], ...] for the given date
   * from /api/therapists/<id>/availability response data.
   */
  function computeFreeIntervals(availData, selectedIsoDate) {
    if (!availData || !availData.availability_configured || availData.is_blocked_date) {
      return [];
    }
    var free = [];
    (availData.windows || []).forEach(function (w) {
      var s = parseHHMM(w.start_time);
      var e = parseHHMM(w.end_time);
      if (s !== null && e !== null && e > s) {
        free.push([s, e]);
      }
    });
    if (!free.length) return [];

    // Exclude already booked (Pending/Confirmed) intervals
    (availData.occupied || []).forEach(function (occ) {
      var os = parseHHMM(occ.start_time);
      var oe = parseHHMM(occ.end_time);
      if (os !== null && oe !== null && oe > os) {
        free = subtractInterval(free, os, oe);
      }
    });

    // Exclude past times if selected date is today (or earlier) in Asia/Manila
    var nowManila = getManilaNowParts();
    if (selectedIsoDate < nowManila.isoDate) {
      return [];
    }
    if (selectedIsoDate === nowManila.isoDate) {
      var earliest = Math.floor(nowManila.minutes / 15) * 15 + 15;
      free = subtractInterval(free, 0, earliest);
    }

    free.sort(function (a, b) {
      return a[0] - b[0];
    });
    return free;
  }

  /**
   * Build list of valid From options: [{ value: minutes, label: '8:00 AM', maxEnd: endMin }]
   */
  function buildFromOptions(freeIntervals) {
    var options = [];
    freeIntervals.forEach(function (iv) {
      var start = Math.ceil(iv[0] / 15) * 15;
      var end = Math.floor(iv[1] / 15) * 15;
      for (var m = start; m + 15 <= end; m += 15) {
        options.push({
          value: m,
          label: minutesToLabel(m),
          maxEnd: Math.min(end, m + MAX_DURATION_MINS),
        });
      }
    });
    return options;
  }

  /**
   * Build list of valid To options for a selected From minute value.
   */
  function buildToOptions(freeIntervals, fromMinutes) {
    if (fromMinutes === null || fromMinutes === undefined || isNaN(fromMinutes)) return [];
    var matching = null;
    for (var i = 0; i < freeIntervals.length; i++) {
      if (fromMinutes >= freeIntervals[i][0] && fromMinutes + 15 <= freeIntervals[i][1]) {
        matching = freeIntervals[i];
        break;
      }
    }
    if (!matching) return [];
    var maxEnd = Math.min(Math.floor(matching[1] / 15) * 15, fromMinutes + MAX_DURATION_MINS);
    var options = [];
    for (var t = fromMinutes + 15; t <= maxEnd; t += 15) {
      options.push({
        value: t,
        label: minutesToLabel(t),
      });
    }
    return options;
  }

  function populateSelect(selectEl, options, preferredValue) {
    if (!selectEl) return null;
    selectEl.textContent = '';
    if (!options.length) {
      var emptyOpt = document.createElement('option');
      emptyOpt.value = '';
      emptyOpt.textContent = 'No times available';
      selectEl.appendChild(emptyOpt);
      selectEl.disabled = true;
      selectEl.value = '';
      return null;
    }
    selectEl.disabled = false;
    var chosen = options[0].value;
    options.forEach(function (opt) {
      var el = document.createElement('option');
      el.value = String(opt.value);
      el.textContent = opt.label;
      if (preferredValue !== null && preferredValue !== undefined && Number(preferredValue) === opt.value) {
        chosen = opt.value;
      }
      selectEl.appendChild(el);
    });
    selectEl.value = String(chosen);
    selectEl.dispatchEvent(new Event('change', { bubbles: true }));
    return chosen;
  }

  async function csrfHeaders(extra) {
    var res = await fetch('/api/csrf', { credentials: 'same-origin' });
    var data = await res.json();
    if (!res.ok || !data.csrf_token) {
      throw new Error('Could not prepare a secure request.');
    }
    return Object.assign({}, extra || {}, { 'X-CSRF-Token': data.csrf_token });
  }

  global.SolaceSchedulePicker = {
    toIsoDate: toIsoDate,
    formatDateLong: formatDateLong,
    formatMonthTitle: formatMonthTitle,
    sameDay: sameDay,
    minutesToLabel: minutesToLabel,
    minutesToIsoDateTime: minutesToIsoDateTime,
    formatDuration: formatDuration,
    computeFreeIntervals: computeFreeIntervals,
    buildFromOptions: buildFromOptions,
    buildToOptions: buildToOptions,
    populateSelect: populateSelect,
    csrfHeaders: csrfHeaders,
  };
})(window);
