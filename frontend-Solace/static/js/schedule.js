(() => {
  const form = document.getElementById('appointment-request');
  if (!form) return;
  const submit = form.querySelector('button[type="submit"]');
  const status = document.getElementById('appointment-request-status');
  const uncertain = 'The result is uncertain. Reload your schedule to check whether the request was saved before trying again.';

  submit.disabled = false;
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;

    const fields = new FormData(form);
    const therapistId = Number(fields.get('therapist_id'));
    if (!Number.isSafeInteger(therapistId) || therapistId <= 0) {
      status.textContent = 'Choose a valid therapist.';
      return;
    }
    const payload = { therapist_id: therapistId, date: fields.get('date'), time: fields.get('time') };

    submit.disabled = true;
    status.textContent = 'Sending request…';
    try {
      const response = await fetch(form.action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': fields.get('csrf_token') },
        body: JSON.stringify(payload),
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

      const list = document.getElementById('appointment-history');
      const items = list.querySelector('ul') || document.createElement('ul');
      list.querySelector('p')?.remove();
      const item = document.createElement('li');
      item.dataset.appointmentId = appointment.id;
      item.textContent = `${appointment.therapist} · ${appointment.display_date} at ${appointment.time} PHT · ${appointment.status}`;
      items.prepend(item);
      if (!items.parentElement) list.append(items);
      form.elements.date.value = '';
      form.elements.time.value = '';
      status.textContent = 'Request submitted. Your appointment is pending confirmation.';
    } catch {
      status.textContent = uncertain;
    } finally {
      submit.disabled = false;
    }
  });
})();
