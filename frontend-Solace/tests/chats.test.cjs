const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../static/js/chats.js'), 'utf8');
const ROOT = '/api/conversations';
const THREAD = ROOT + '/9007199254740993/messages';

class Element {
  constructor() {
    this.children = [];
    this.events = {};
    this.attributes = {};
  }
  get childElementCount() { return this.children.length; }
  append(...children) { this.children.push(...children); }
  prepend(...children) { this.children.unshift(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(name, handler) { this.events[name] = handler; }
  setAttribute(name, value) { this.attributes[name] = value; }
  querySelectorAll() { return this.children.map((item) => item.children[0]); }
  focus() {}
}

function fixture(responses) {
  const elements = new Map();
  function getElementById(id) {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  }
  getElementById('chat-layout').dataset = { userId: '7', conversationsUrl: ROOT, recipientsUrl: ROOT + '/recipients' };
  getElementById('chat-new-form').hidden = true;
  const form = getElementById('chat-composer');
  form.elements = { csrf_token: { value: 'fixture-token' } };
  form.querySelector = () => getElementById('send');
  const requests = [];
  runInNewContext(script, {
    document: { getElementById, createElement: () => new Element() },
    fetch: async (url, options) => {
      requests.push({ url, options });
      const [status, data] = await responses.shift();
      return { status, json: async () => data };
    },
  });
  return { element: (name) => getElementById('chat-' + name), requests };
}

const turn = () => new Promise(setImmediate);
const contact = [200, { conversations: [{ id: '9007199254740993', participant: { name: 'Peer' } }] }];

test('renders server-ordered messages, pages backward, and sends using the session token', async () => {
  const { element, requests } = fixture([
    contact,
    [200, { messages: [{ sender_id: '8', body: '<b>Plain text</b>' }], next_before: '9' }],
    [200, { messages: [{ sender_id: '8', body: 'Earlier message' }], next_before: null }],
    [201, { message: { sender_id: '7', body: 'Hello' } }],
  ]);
  await turn();
  const selected = element('contacts').children[0].children[0];
  await selected.events.click();
  assert.equal(selected.attributes['aria-pressed'], 'true');
  assert.equal(element('messages').children[0].children[1].textContent, '<b>Plain text</b>');
  await element('older').events.click();
  assert.equal(element('messages').children[0].children[1].textContent, 'Earlier message');
  assert.equal(requests[2].url, THREAD + '?before=9');
  element('body').value = ' Hello ';
  await element('composer').events.submit({ preventDefault() {} });
  assert.equal(requests[3].url, THREAD);
  assert.equal(requests[3].options.headers['X-CSRF-Token'], 'fixture-token');
  assert.deepEqual(JSON.parse(requests[3].options.body), { body: 'Hello' });
  assert.equal(element('messages').children.at(-1).children[0].textContent, 'You');
  assert.equal(element('body').value, '');
});

test('failed sends retain the draft and show the server error', async () => {
  const { element } = fixture([
    contact,
    [200, { messages: [], next_before: null }],
    [403, { error: 'Invalid form token.' }],
  ]);
  await turn();
  await element('contacts').children[0].children[0].events.click();
  assert.equal(element('status').textContent, 'No messages yet.');
  element('body').value = 'My draft';
  await element('composer').events.submit({ preventDefault() {} });
  assert.match(element('status').textContent, /Invalid form token/);
  assert.equal(element('body').value, 'My draft');
  assert.equal(element('messages').children.length, 0);
});

test('storage errors remain distinct from an empty conversation list', async () => {
  const { element } = fixture([
    [503, { error: 'Messaging storage is unavailable.' }],
    [200, { conversations: [] }],
  ]);
  await turn();
  assert.match(element('list-status').textContent, /storage is unavailable/);
  assert.equal(element('retry').hidden, false);
  await element('retry').events.click();
  assert.match(element('list-status').textContent, /No conversations yet/);
  assert.equal(element('retry').hidden, true);
});

test('loads eligible recipients, opens the new conversation, and blocks repeated submission', async () => {
  let finish;
  const pending = new Promise((resolve) => { finish = resolve; });
  const { element, requests } = fixture([
    [200, { conversations: [] }],
    [200, { recipients: [{ id: '12', name: 'Peer', role: 'therapist' }] }],
    pending,
    [200, { messages: [], next_before: null }],
  ]);
  await turn();
  await element('new').events.click();
  assert.equal(element('new-form').hidden, false);
  assert.equal(requests[1].url, ROOT + '/recipients');
  assert.equal(element('recipient').children[1].textContent, 'Peer (therapist)');
  element('recipient').value = '12';
  element('recipient').events.change();
  const event = { preventDefault() {} };
  const submit = element('new-form').events.submit(event);
  assert.equal(element('start').disabled, true);
  await element('new-form').events.submit(event);
  assert.equal(requests.length, 3);
  assert.equal(requests[2].options.headers['X-CSRF-Token'], 'fixture-token');
  assert.deepEqual(JSON.parse(requests[2].options.body), { recipient_id: '12' });
  finish([201, { conversation: { id: '19', participant: { name: 'Peer' } } }]);
  await submit;
  assert.equal(element('contacts').children.length, 1);
  assert.equal(element('title').textContent, 'Peer');
  assert.equal(element('new-form').hidden, true);
  assert.equal(requests[3].url, ROOT + '/19/messages');
});

test('failed creation preserves the recipient and retry opens the existing thread', async () => {
  const { element, requests } = fixture([
    contact,
    [200, { recipients: [{ id: '12', name: 'Peer', role: 'client' }] }],
    [404, { error: 'Recipient not found.' }],
    [200, { conversation: { id: '9007199254740993', participant: { name: 'Peer' } } }],
    [200, { messages: [], next_before: null }],
  ]);
  await turn();
  await element('new').events.click();
  element('recipient').value = '12';
  const event = { preventDefault() {} };
  await element('new-form').events.submit(event);
  assert.match(element('new-status').textContent, /Recipient not found/);
  assert.equal(element('recipient').value, '12');
  assert.equal(element('new-form').hidden, false);
  await element('new-form').events.submit(event);
  assert.equal(element('contacts').children.length, 1);
  assert.equal(requests[4].url, THREAD);
});
