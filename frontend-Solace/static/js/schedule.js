(() => {
  const form = document.getElementById('appointment-request');
  if (!form) return;
  const submit = form.querySelector('button[type="submit"]');
  const status = document.getElementById('appointment-request-status');
  const review = document.getElementById('appointment-request-review');
  const history = document.querySelector('#appointment-history ul');
  const empty = document.getElementById('appointment-history-empty');
  const uncertain = 'The result is uncertain. Reload your schedule to check whether the request was saved before trying again.';
  const dateFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'long', timeZone: 'UTC' });
  let requestToReview;

  submit.disabled = false;
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (submit.disabled) return;

    const fields = new FormData(form);
    const therapistId = Number(fields.get('therapist_id'));
    if (!Number.isSafeInteger(therapistId) || therapistId <= 0) {
      status.textContent = 'Choose a valid therapist.';
      return;
    }
    const payload = { therapist_id: therapistId, date: fields.get('date'), time: fields.get('time') };
    const selectedDate = new Date(`${payload.date}T00:00:00Z`);
    requestToReview = { payload, csrfToken: fields.get('csrf_token') };
    status.textContent = '';
    document.getElementById('review-request-therapist').textContent = form.elements.therapist_id.selectedOptions[0].text;
    document.getElementById('review-request-date').textContent = Number.isNaN(selectedDate.getTime())
      ? payload.date
      : dateFormat.format(selectedDate);
    document.getElementById('review-request-time').textContent = `${payload.time} PHT`;
    review.returnValue = '';
    review.showModal();
  });

  review.addEventListener('close', async () => {
    const request = requestToReview;
    requestToReview = undefined;
    if (!request || review.returnValue !== 'confirm') return;
    submit.disabled = true;
    status.textContent = 'Sending request…';
    try {
      const response = await fetch(form.action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': request.csrfToken },
        body: JSON.stringify(request.payload),
      });
      const appointment = await response.json().catch(() => null);
      if (response.status !== 201) {
        status.textContent = response.status >= 400 && response.status < 500
          ? (appointment?.error || 'The request could not be saved.')
          : uncertain;
        return;
      }
      if (!appointment || !Number.isSafeInteger(appointment.id) || appointment.id <= 0 ||
          appointment.status !== 'Pending' ||
          ![appointment.therapist, appointment.display_date, appointment.time].every(
            (value) => typeof value === 'string' && value.trim()
          )) {
        status.textContent = uncertain;
        return;
      }

      const item = document.createElement('li');
      item.dataset.appointmentId = appointment.id;
      item.dataset.appointmentDate = request.payload.date;
      const details = document.createElement('div');
      const therapist = document.createElement('strong');
      therapist.textContent = appointment.therapist;
      const time = document.createElement('p');
      time.textContent = `${appointment.display_date} at ${appointment.time} PHT`;
      const badge = document.createElement('span');
      badge.className = 'dashboard-status';
      badge.textContent = appointment.status;
      details.append(therapist, time);
      item.append(details, badge);
      const following = [...history.children].find(({ dataset }) =>
        dataset.appointmentDate < item.dataset.appointmentDate ||
        (dataset.appointmentDate === item.dataset.appointmentDate &&
          BigInt(dataset.appointmentId) < BigInt(appointment.id))
      );
      history.insertBefore(item, following ?? null);
      history.hidden = false;
      empty.hidden = true;
      form.elements.date.value = '';
      const selectedTime = form.querySelector('input[name="time"]:checked');
      if (selectedTime) selectedTime.checked = false;
      status.textContent = 'Request submitted. Your appointment is pending confirmation.';
    } catch {
      status.textContent = uncertain;
    } finally {
      submit.disabled = false;
    }
  });
})();
