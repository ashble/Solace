const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');
const path = require('node:path');

const script = readFileSync(path.join(__dirname, '../static/js/sean-pages.js'), 'utf8');

function fixture(status, response) {
  const badge = {};
  const row = {
    dataset: { appointmentId: '12', status },
    querySelector: (selector) => selector === '.status-badge' ? badge : null,
    querySelectorAll: () => [],
  };
  const dialog = {
    dataset: {},
    showModal() { this.open = true; },
    close() { this.open = false; },
  };
  const decisions = ['Confirmed', 'Completed', 'Cancelled'].map((value) => ({
    dataset: { reviewDecision: value },
  }));
  const fields = Object.fromEntries(
    ['#reviewClient', '#reviewEmail', '#reviewSchedule', '#reviewSession', '#reviewStatus',
      '#reviewFeedback', '[data-appointment-feedback]'].map((name) => [name, {}])
  );
  fields['#appointmentReview'] = dialog;
  fields['.account-logout-form input[name="csrf_token"]'] = { value: 'fixture-token' };
  fields['.appointment-table tbody'] = {
    querySelectorAll: () => [],
    querySelector: () => null,
  };
  let openReview;
  const review = {
    closest: () => row,
    addEventListener: (_, handler) => { openReview = handler; },
  };
  const requests = [];
  runInNewContext(script, {
    document: {
      querySelector: (selector) => fields[selector],
      querySelectorAll: (selector) => selector === '[data-review-decision]' ? decisions
        : selector === '[data-review]' ? [review] : [],
    },
    window: { confirm: () => true },
    fetch: async (url, options) => {
      requests.push({ url, ...options });
      return { status: response.status, json: async () => response.body };
    },
  });
  openReview();
  return { decisions, dialog, row, requests, openReview, feedback: fields['#reviewFeedback'] };
}

test('review actions match supported statuses', () => {
  for (const [status, visible] of [
    ['Pending', ['Confirmed']],
    ['Confirmed', ['Completed', 'Cancelled']],
    ['Completed', []],
    ['Cancelled', []],
  ]) {
    const { decisions } = fixture(status);
    assert.deepEqual(decisions.filter((button) => !button.hidden)
      .map((button) => button.dataset.reviewDecision), visible);
  }
});

for (const status of ['Completed', 'Cancelled']) {
  test(`confirmed appointment can become ${status}`, async () => {
    const state = fixture('Confirmed', { status: 200, body: { id: 12, status, evaluated_at: 1 } });
    await state.decisions.find((button) => button.dataset.reviewDecision === status).onclick();
    const [request] = state.requests;
    assert.equal(request.url, '/api/appointments/12');
    assert.equal(request.method, 'PATCH');
    assert.equal(request.headers['X-CSRF-Token'], 'fixture-token');
    assert.deepEqual(JSON.parse(request.body), { status, expected_status: 'Confirmed' });
    assert.equal(state.row.dataset.status, status);
    assert.equal(state.dialog.open, false);
  });
}

test('stale response requires reload and disables further decisions', async () => {
  const state = fixture('Confirmed', { status: 409, body: { code: 'stale_state' } });
  await state.decisions[1].onclick();
  assert.equal(state.row.dataset.status, 'Confirmed');
  assert.match(state.feedback.textContent, /Reload/);
  state.openReview();
  assert.ok(state.decisions.every((button) => button.disabled));
  await state.decisions[2].onclick();
  assert.equal(state.requests.length, 1);
});
