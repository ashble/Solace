(() => {
  const byId = (id) => document.getElementById(id);
  const layout = byId('chat-layout');
  const contacts = byId('chat-contacts');
  const picker = byId('chat-contact-picker');
  const listStatus = byId('chat-list-status');
  const status = byId('chat-status');
  const retry = byId('chat-retry');
  const refresh = byId('chat-refresh');
  const older = byId('chat-older');
  const messages = byId('chat-messages');
  const composer = byId('chat-composer');
  const body = byId('chat-body');
  const send = composer.querySelector('button');
  const csrf = composer.elements.csrf_token.value;
  const root = layout.dataset.conversationsUrl;
  const newButton = byId('chat-new');
  const newForm = byId('chat-new-form');
  const recipient = byId('chat-recipient');
  const start = byId('chat-start');
  const newStatus = byId('chat-new-status');
  const contactButtons = new Map();
  let creating = false;
  let conversation;
  let cursor;
  let loading = false;
  let sending = false;
  let ready = false;
  let selection = 0;

  function updateControls() {
    picker.disabled = sending || creating;
    refresh.disabled = !conversation || loading || sending || creating;
    older.hidden = !cursor;
    older.disabled = loading || sending || creating;
    body.disabled = !ready || loading || sending || creating;
    send.disabled = body.disabled;
  }

  async function requestJson(url, options, expectedStatuses = [200]) {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => null);
    if (!expectedStatuses.includes(response.status) || !data) {
      throw new Error(data?.error || 'Messaging is temporarily unavailable.');
    }
    return data;
  }

  function messageUrl() {
    return `${root}/${encodeURIComponent(conversation.id)}/messages`;
  }

  function makeMessage(item) {
    const line = document.createElement('li');
    const own = item.sender_id === layout.dataset.userId;
    line.className = own ? 'chat-message chat-message-own' : 'chat-message';
    const author = document.createElement('strong');
    author.textContent = own ? 'You' : conversation.participant.name;
    const text = document.createElement('p');
    text.textContent = item.body;
    line.append(author, text);
    return line;
  }

  async function loadMessages(before = null) {
    const currentSelection = selection;
    const url = messageUrl() + (before ? `?before=${encodeURIComponent(before)}` : '');
    loading = true;
    status.textContent = 'Loading messages…';
    updateControls();
    try {
      const data = await requestJson(url);
      if (currentSelection !== selection) return;
      const lines = data.messages.map(makeMessage);
      cursor = data.next_before;
      if (before) {
        const previousHeight = messages.scrollHeight;
        messages.prepend(...lines);
        messages.scrollTop += messages.scrollHeight - previousHeight;
      } else {
        messages.replaceChildren(...lines);
        messages.scrollTop = messages.scrollHeight;
      }
      ready = true;
      status.textContent = messages.childElementCount ? '' : 'No messages yet.';
    } catch (error) {
      if (currentSelection === selection) {
        if (!before) ready = false;
        status.textContent = error.message;
      }
    } finally {
      if (currentSelection === selection) {
        loading = false;
        updateControls();
      }
    }
  }

  function selectConversation(item, button) {
    if (sending || conversation === item) return;
    selection += 1;
    conversation = item;
    cursor = null;
    ready = false;
    body.value = '';
    messages.replaceChildren();
    byId('chat-title').textContent = item.participant.name;
    contacts.querySelectorAll('button').forEach((entry) => {
      entry.setAttribute('aria-pressed', String(entry === button));
    });
    return loadMessages();
  }

  function addContact(item, prepend = false) {
    const entry = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = item.participant.name;
    button.setAttribute('aria-pressed', String(conversation?.id === item.id));
    button.addEventListener('click', () => selectConversation(item, button));
    entry.append(button);
    if (prepend) contacts.prepend(entry);
    else contacts.append(entry);
    const contact = { item, button };
    contactButtons.set(item.id, contact);
    return contact;
  }

  async function loadConversations() {
    retry.hidden = true;
    listStatus.textContent = 'Loading conversations…';
    try {
      const { conversations } = await requestJson(root);
      contacts.replaceChildren();
      contactButtons.clear();
      for (const item of conversations) addContact(item);
      listStatus.textContent = conversations.length ? '' : 'No conversations yet.';
      newButton.disabled = false;
    } catch (error) {
      listStatus.textContent = error.message;
      retry.hidden = false;
    }
  }

  function showNewForm(show) {
    newForm.hidden = !show;
    newButton.setAttribute('aria-expanded', String(show));
  }

  newButton.addEventListener('click', async () => {
    if (!newForm.hidden) {
      showNewForm(false);
      return;
    }
    showNewForm(true);
    newButton.disabled = true;
    recipient.disabled = true;
    start.disabled = true;
    newStatus.textContent = 'Loading recipients…';
    try {
      const { recipients } = await requestJson(layout.dataset.recipientsUrl);
      const prompt = document.createElement('option');
      prompt.value = '';
      prompt.textContent = 'Choose a recipient';
      recipient.replaceChildren(prompt);
      for (const peer of recipients) {
        const option = document.createElement('option');
        option.value = peer.id;
        option.textContent = `${peer.name} (${peer.role})`;
        recipient.append(option);
      }
      recipient.value = '';
      newStatus.textContent = recipients.length ? '' : 'No eligible recipients are available.';
      recipient.disabled = !recipients.length;
    } catch (error) {
      newStatus.textContent = `${error.message} Close and reopen this form to try again.`;
    } finally {
      newButton.disabled = false;
      if (!recipient.disabled) recipient.focus();
    }
  });

  recipient.addEventListener('change', () => { start.disabled = !recipient.value || creating; });
  newForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (creating || sending || recipient.disabled || !recipient.value) return;
    creating = true;
    newButton.disabled = recipient.disabled = start.disabled = true;
    newStatus.textContent = 'Opening conversation…';
    updateControls();
    try {
      const result = await requestJson(root, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ recipient_id: recipient.value }),
      }, [200, 201]);
      const item = result.conversation;
      const contact = contactButtons.get(item.id) || addContact(item, true);
      listStatus.textContent = '';
      showNewForm(false);
      contact.button.focus();
      await selectConversation(contact.item, contact.button);
    } catch (error) {
      newStatus.textContent = error.message;
    } finally {
      creating = false;
      newButton.disabled = recipient.disabled = start.disabled = false;
      updateControls();
    }
  });

  composer.addEventListener('submit', async (event) => {
    event.preventDefault();
    const text = body.value.trim();
    if (!ready || sending || creating || loading || !text) return;
    sending = true;
    status.textContent = 'Sending message…';
    updateControls();
    try {
      const { message } = await requestJson(messageUrl(), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ body: text }),
      }, [201]);
      const line = makeMessage(message);
      messages.append(line);
      messages.scrollTop = messages.scrollHeight;
      body.value = '';
      status.textContent = 'Message sent.';
    } catch (error) {
      status.textContent = `${error.message} Refresh messages before retrying if delivery is unclear.`;
    } finally {
      sending = false;
      updateControls();
      body.focus();
    }
  });

  retry.addEventListener('click', loadConversations);
  refresh.addEventListener('click', () => loadMessages());
  older.addEventListener('click', () => loadMessages(cursor));
  loadConversations();
})();
