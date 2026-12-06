// Loaded only by the assigned booking, appointment, and profile pages.
(() => {
  const csrfToken = document.querySelector('.account-logout-form input[name="csrf_token"]')?.value;
  const profileForm = document.querySelector('#profileForm');
  if (profileForm) {
    profileForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      const notice = document.querySelector('#profileEditorNotice');
      try {
        const response = await fetch(`/api/profile/${profileForm.dataset.role}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
          body: JSON.stringify(Object.fromEntries(new FormData(profileForm)))
        });
        if (!response.ok) throw new Error('Profile save failed');
        document.querySelector('#profileEditor')?.close();
        const savedNotice = document.querySelector('#profileNotice');
        if (savedNotice) savedNotice.textContent = 'Profile updated successfully.';
        window.setTimeout(() => window.location.reload(), 450);
      } catch {
        if (notice) notice.textContent = 'Could not save changes. Please try again.';
      }
    });
  }

  const feedback = document.querySelector('[data-appointment-feedback]');
  const reviewDialog = document.querySelector('#appointmentReview');
  const reviewFeedback = document.querySelector('#reviewFeedback');
  const reviewDecisions = [...document.querySelectorAll('[data-review-decision]')];
  const reviewTransitions = { Pending: ['Confirmed'], Confirmed: ['Completed', 'Cancelled'] };
  const inFlight = new WeakSet();
  const needsRefresh = new WeakSet();

  function reviewing(row) {
    return reviewDialog?.open && reviewDialog.dataset.appointmentId === row.dataset.appointmentId;
  }

  function showFeedback(row, message) {
    feedback.textContent = message;
    if (reviewing(row)) reviewFeedback.textContent = message;
  }

  function setDecisionDisabled(row, disabled) {
    row.querySelectorAll('[data-decision]').forEach((button) => { button.disabled = disabled; });
    if (reviewing(row)) reviewDecisions.forEach((button) => { button.disabled = disabled; });
  }

  function applyDecision(row, status, evaluatedAt) {
    row.dataset.status = status;
    const badge = row.querySelector('.status-badge');
    badge.className = `status-badge status-${status.toLowerCase()}`;
    badge.textContent = status;
    row.querySelectorAll('[data-decision]').forEach((button) => button.remove());
    const result = row.querySelector('[data-decision-result]');
    if (result) {
      result.textContent = status;
      result.className = `booking-action-label${status === 'Confirmed' ? ' accepted-label' : ''}${status === 'Cancelled' ? ' declined-label' : ''}`;
      result.hidden = false;
    }
    if (reviewing(row)) reviewDialog.close();
    refreshStatusCounts(evaluatedAt);
    renderRows();
  }

  async function updateAppointment(row, status) {
    if (inFlight.has(row) || needsRefresh.has(row)) return;
    const expectedStatus = row.dataset.status;
    const action = status === 'Confirmed' ? 'confirm' : status === 'Completed' ? 'complete'
      : expectedStatus === 'Pending' ? 'reject' : 'cancel';
    if (!window.confirm(`Do you want to ${action} this appointment?`)) return;

    inFlight.add(row);
    setDecisionDisabled(row, true);
    showFeedback(row, 'Saving appointment decision…');
    try {
      const response = await fetch(`/api/appointments/${row.dataset.appointmentId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
        body: JSON.stringify({ status, expected_status: expectedStatus })
      });
      const result = await response.json().catch(() => null);
      if (response.status === 409) {
        if (result?.code === 'stale_state') {
          needsRefresh.add(row);
          showFeedback(row, 'This appointment has changed. Reload the list before acting again.');
        } else if (result?.code === 'slot_conflict') {
          showFeedback(row, 'You already confirmed another appointment at that time.');
        } else {
          showFeedback(row, 'This appointment cannot be changed as requested. Reload the list to check its status.');
        }
        return;
      }
      if (response.status === 403) {
        showFeedback(row, 'You do not have permission to make this change, or your session expired.');
        return;
      }
      if (response.status === 404) {
        needsRefresh.add(row);
        showFeedback(row, 'This appointment is no longer available. Reload the list.');
        return;
      }
      if (response.status !== 200) {
        showFeedback(row, 'Could not verify the appointment update. Reload the list to check its status.');
        return;
      }
      if (!result || String(result.id) !== row.dataset.appointmentId || result.status !== status ||
          !Number.isFinite(result.evaluated_at)) {
        showFeedback(row, 'Could not verify the appointment update. Reload the list to check its status.');
        return;
      }
      applyDecision(row, result.status, result.evaluated_at);
      const messages = {
        confirm: 'Appointment confirmed.',
        reject: 'Appointment request rejected.',
        cancel: 'Appointment cancelled.',
        complete: 'Appointment completed.',
      };
      showFeedback(row, messages[action]);
    } catch {
      showFeedback(row, 'The result is uncertain. Reload the appointment list to check its status before trying again.');
    } finally {
      inFlight.delete(row);
      setDecisionDisabled(row, needsRefresh.has(row));
    }
  }

  document.querySelectorAll('[data-appointment-id] [data-decision]').forEach((button) => {
    button.addEventListener('click', () => updateAppointment(button.closest('[data-appointment-id]'), button.dataset.decision));
  });

  document.querySelectorAll('[data-review]').forEach((button) => {
    button.addEventListener('click', () => {
      const row = button.closest('[data-appointment-id]');
      reviewDialog.dataset.appointmentId = row.dataset.appointmentId;
      document.querySelector('#reviewClient').textContent = row.dataset.client;
      document.querySelector('#reviewEmail').textContent = row.dataset.email;
      document.querySelector('#reviewSchedule').textContent = row.dataset.scheduleLabel;
      document.querySelector('#reviewSession').textContent = row.dataset.session;
      document.querySelector('#reviewStatus').textContent = row.dataset.status;
      reviewFeedback.textContent = needsRefresh.has(row) ? 'Reload the list to check the current status.' : '';
      const transitions = reviewTransitions[row.dataset.status] || [];
      reviewDecisions.forEach((decision) => {
        decision.hidden = !transitions.includes(decision.dataset.reviewDecision);
        decision.disabled = inFlight.has(row) || needsRefresh.has(row);
        decision.onclick = () => updateAppointment(row, decision.dataset.reviewDecision);
      });
      reviewDialog.showModal();
    });
  });

  const search = document.querySelector('.booking-search');
  const statusFilter = document.querySelector('.booking-filter');
  const bookingFilters = Array.from(document.querySelectorAll('[data-booking-filter]'));
  const sortOrder = document.querySelector('.booking-sort');
  const tableBody = document.querySelector('.appointment-table tbody');
  if (!tableBody) return;

  const rows = Array.from(tableBody.querySelectorAll('tr[data-appointment-id]'));
  const noResults = tableBody.querySelector('.no-filter-results');
  const pageSize = 10;
  let currentPage = 1;
  const pagination = document.querySelector('.booking-pagination');
  const previousButton = pagination?.querySelector('.previous-page');
  const nextButton = pagination?.querySelector('.next-page');

  function refreshStatusCounts(now) {
    bookingFilters.forEach((button) => {
      const status = button.dataset.bookingFilter;
      const count = rows.filter((row) => status === 'all' || row.dataset.status === status).length;
      button.textContent = `${button.dataset.filterLabel} (${count})`;
    });
    const upcomingCount = document.querySelector('[data-appointment-stat="upcoming"]');
    if (!upcomingCount) return;
    const upcoming = rows.filter((row) => row.dataset.status === 'Confirmed' && Number(row.dataset.schedule) >= now);
    upcoming.sort((left, right) => Number(left.dataset.schedule) - Number(right.dataset.schedule));
    upcomingCount.textContent = upcoming.length;
    document.querySelector('[data-appointment-stat="pending"]').textContent =
      rows.filter((row) => row.dataset.status === 'Pending').length;
    document.querySelector('[data-appointment-stat="active_users"]').textContent =
      new Set(rows.filter((row) => row.dataset.status !== 'Cancelled').map((row) => row.dataset.clientId)).size;
    document.querySelector('[data-appointment-stat="next_session"]').textContent = upcoming.length ? `${upcoming[0].dataset.time} PHT` : '—';
  }

  function renderRows() {
    const query = (search?.value || '').trim().toLowerCase();
    const status = statusFilter?.value || bookingFilters.find((button) => button.getAttribute('aria-pressed') === 'true')?.dataset.bookingFilter || 'all';
    const matching = rows.filter((row) =>
      (!query || row.dataset.search.includes(query)) && (status === 'all' || row.dataset.status === status)
    );
    const direction = sortOrder?.value === 'asc' ? 1 : -1;
    matching.sort((left, right) => (Number(left.dataset.schedule) - Number(right.dataset.schedule)) * direction);

    const pageCount = Math.max(1, Math.ceil(matching.length / pageSize));
    currentPage = Math.min(currentPage, pageCount);
    const pageRows = matching.slice((currentPage - 1) * pageSize, currentPage * pageSize);
    pageRows.forEach((row) => tableBody.insertBefore(row, noResults));
    rows.forEach((row) => { row.hidden = !pageRows.includes(row); });
    if (noResults) noResults.hidden = matching.length > 0 || rows.length === 0;

    const visibleCount = document.querySelector('#visibleAppointmentCount');
    const totalCount = document.querySelector('#matchingAppointmentCount');
    if (visibleCount) visibleCount.textContent = pageRows.length;
    if (totalCount) totalCount.textContent = matching.length;

    if (pagination) {
      pagination.hidden = rows.length === 0;
      pagination.querySelectorAll('.dynamic-page').forEach((button) => button.remove());
      for (let page = 1; page <= pageCount; page += 1) {
        const pageButton = document.createElement('button');
        pageButton.type = 'button';
        pageButton.className = `page-btn dynamic-page${page === currentPage ? ' active-page' : ''}`;
        pageButton.textContent = page;
        pageButton.setAttribute('aria-label', `Page ${page}`);
        pageButton.addEventListener('click', () => { currentPage = page; renderRows(); });
        pagination.insertBefore(pageButton, nextButton);
      }
      if (previousButton) previousButton.disabled = currentPage === 1;
      if (nextButton) nextButton.disabled = currentPage === pageCount;
    }
  }

  search?.addEventListener('input', () => { currentPage = 1; renderRows(); });
  statusFilter?.addEventListener('change', () => { currentPage = 1; renderRows(); });
  bookingFilters.forEach((button) => button.addEventListener('click', () => {
    bookingFilters.forEach((item) => item.setAttribute('aria-pressed', String(item === button)));
    currentPage = 1;
    renderRows();
  }));
  sortOrder?.addEventListener('change', () => { currentPage = 1; renderRows(); });
  previousButton?.addEventListener('click', () => { currentPage -= 1; renderRows(); });
  nextButton?.addEventListener('click', () => { currentPage += 1; renderRows(); });
  renderRows();
})();
