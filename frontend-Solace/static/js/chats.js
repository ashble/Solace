(function () {
  'use strict';

  var layout = document.getElementById('chat-layout');
  var currentUserId = layout ? Number(layout.getAttribute('data-user-id')) : null;
  var contactsList = document.getElementById('contacts-list-container');
  var messagesBox = document.getElementById('chat-messages-box');
  var activeTitle = document.getElementById('active-chat-title');
  var chatForm = document.getElementById('chat-input-form');
  var chatInput = document.getElementById('chat-message-input');
  var newChatBtn = document.getElementById('new-chat-btn');
  var newChatModal = document.getElementById('new-chat-modal');
  var newChatForm = document.getElementById('new-chat-form');
  var newChatName = document.getElementById('new-chat-input-name');
  var newChatIntro = document.getElementById('new-chat-input-intro');
  var reportModal = document.getElementById('report-modal');
  var reportPreview = document.getElementById('report-modal-msg-preview');
  var reportReasonInput = document.getElementById('report-reason-input');
  var submitReportBtn = document.getElementById('submit-report-btn');
  var toastEl = document.getElementById('toast-notification');
  var toastMsg = document.getElementById('toast-message');

  var conversations = [];
  var activeConversationId = null;
  var reportedTarget = { participantName: '', body: '' };

  function letterFor(name) {
    var clean = String(name || '').replace(/^(dr|mr|mrs|ms)\.?\s+/i, '').trim();
    return clean ? clean.charAt(0).toUpperCase() : '?';
  }

  async function csrfHeaders(extra) {
    var res = await fetch('/api/csrf', { credentials: 'same-origin' });
    var data = await res.json();
    if (!res.ok || !data.csrf_token) {
      throw new Error('Could not prepare a secure request.');
    }
    return Object.assign({}, extra || {}, { 'X-CSRF-Token': data.csrf_token });
  }

  function showToast(text) {
    if (!toastEl || !toastMsg) return;
    toastMsg.textContent = text;
    toastEl.classList.add('is-visible');
    setTimeout(function () {
      toastEl.classList.remove('is-visible');
    }, 3000);
  }

  function openModal(el) {
    if (el) el.classList.add('is-open');
  }

  function closeModal(el) {
    if (el) el.classList.remove('is-open');
  }

  function renderContacts() {
    contactsList.textContent = '';
    if (!conversations.length) {
      var empty = document.createElement('p');
      empty.className = 'contacts-empty';
      empty.textContent = 'No conversations yet. Start a new chat.';
      contactsList.appendChild(empty);
      activeTitle.textContent = 'No conversation selected';
      messagesBox.textContent = '';
      return;
    }

    conversations.forEach(function (conv) {
      var pill = document.createElement('div');
      pill.className = 'contact-pill' + (conv.id === activeConversationId ? ' is-active' : '');
      pill.setAttribute('data-contact-id', String(conv.id));

      var avatar = document.createElement('div');
      avatar.className = 'avatar avatar-sm';
      avatar.textContent = letterFor(conv.participant.name);

      var nameSpan = document.createElement('span');
      nameSpan.className = 'contact-name';
      nameSpan.textContent = conv.participant.name;

      pill.appendChild(avatar);
      pill.appendChild(nameSpan);
      pill.addEventListener('click', function () {
        selectConversation(conv.id);
      });
      contactsList.appendChild(pill);
    });
  }

  function renderMessages(messages, peerName) {
    messagesBox.textContent = '';
    if (!messages.length) {
      var empty = document.createElement('p');
      empty.className = 'chat-empty-state';
      empty.textContent = 'No messages yet. Say hello to start the conversation.';
      messagesBox.appendChild(empty);
      return;
    }

    messages.forEach(function (msg) {
      var isSent = currentUserId !== null && msg.sender_id === currentUserId;
      var row = document.createElement('div');
      row.className = 'message-row ' + (isSent ? 'is-sent' : 'is-received');

      var bubble = document.createElement('div');
      bubble.className = 'message-bubble';
      bubble.textContent = msg.body;
      row.appendChild(bubble);

      if (!isSent) {
        var reportBtn = document.createElement('button');
        reportBtn.type = 'button';
        reportBtn.className = 'report-message-btn';
        reportBtn.title = 'Report message';
        reportBtn.textContent = 'Report';
        reportBtn.addEventListener('click', function () {
          reportedTarget = { participantName: peerName, body: msg.body };
          reportPreview.textContent = '"' + msg.body + '"';
          reportReasonInput.value = '';
          openModal(reportModal);
        });
        row.appendChild(reportBtn);
      }

      messagesBox.appendChild(row);
    });
    messagesBox.scrollTop = messagesBox.scrollHeight;
  }

  async function selectConversation(conversationId) {
    activeConversationId = conversationId;
    var conv = conversations.find(function (c) { return c.id === conversationId; });
    if (conv) {
      activeTitle.textContent = conv.participant.name;
    }
    renderContacts();

    var res = await fetch('/api/conversations/' + encodeURIComponent(conversationId) + '/messages', {
      credentials: 'same-origin'
    });
    if (!res.ok) {
      showToast('Could not load messages.');
      return;
    }
    var data = await res.json();
    renderMessages(data.messages || [], conv ? conv.participant.name : 'Participant');
  }

  async function loadConversations(selectId) {
    var res = await fetch('/api/conversations', { credentials: 'same-origin' });
    if (!res.ok) {
      showToast('Could not load conversations.');
      return;
    }
    var data = await res.json();
    conversations = data.conversations || [];
    if (selectId && conversations.some(function (c) { return c.id === selectId; })) {
      activeConversationId = selectId;
    } else if (!conversations.some(function (c) { return c.id === activeConversationId; })) {
      activeConversationId = conversations.length ? conversations[0].id : null;
    }
    renderContacts();
    if (activeConversationId !== null) {
      await selectConversation(activeConversationId);
    }
  }

  if (chatForm) {
    chatForm.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (!activeConversationId) {
        showToast('Please select or start a conversation first.');
        return;
      }
      var body = (chatInput.value || '').trim();
      if (!body) return;

      try {
        var headers = await csrfHeaders({ 'Content-Type': 'application/json' });
        var res = await fetch('/api/conversations/' + encodeURIComponent(activeConversationId) + '/messages', {
          method: 'POST',
          credentials: 'same-origin',
          headers: headers,
          body: JSON.stringify({ body: body })
        });
        var data = await res.json();
        if (!res.ok) {
          showToast(data.error || 'Could not send message.');
          return;
        }
        chatInput.value = '';
        await selectConversation(activeConversationId);
      } catch (err) {
        showToast(err.message || 'Could not send message.');
      }
    });
  }

  if (newChatBtn) {
    newChatBtn.addEventListener('click', function () {
      newChatName.value = '';
      newChatIntro.value = '';
      openModal(newChatModal);
    });
  }

  ['new-chat-close-btn', 'new-chat-cancel-btn'].forEach(function (id) {
    var btn = document.getElementById(id);
    if (btn) btn.addEventListener('click', function () { closeModal(newChatModal); });
  });

  ['modal-close-btn', 'modal-cancel-btn'].forEach(function (id) {
    var btn = document.getElementById(id);
    if (btn) btn.addEventListener('click', function () { closeModal(reportModal); });
  });

  if (newChatForm) {
    newChatForm.addEventListener('submit', async function (event) {
      event.preventDefault();
      var query = (newChatName.value || '').trim();
      var intro = (newChatIntro.value || '').trim();
      if (!query) return;

      try {
        var tRes = await fetch('/api/therapists', { credentials: 'same-origin' });
        var tData = await tRes.json();
        var therapists = tData.therapists || [];
        var lower = query.toLowerCase();
        var match = therapists.find(function (t) {
          return String(t.id) === query || t.name.toLowerCase() === lower || t.name.toLowerCase().includes(lower);
        });
        if (!match) {
          showToast('No listed counselor matched "' + query + '".');
          return;
        }

        var headers = await csrfHeaders({ 'Content-Type': 'application/json' });
        var cRes = await fetch('/api/conversations', {
          method: 'POST',
          credentials: 'same-origin',
          headers: headers,
          body: JSON.stringify({ therapist_id: match.id })
        });
        var cData = await cRes.json();
        if (!cRes.ok) {
          showToast(cData.error || 'Could not start conversation.');
          return;
        }

        if (intro) {
          var mHeaders = await csrfHeaders({ 'Content-Type': 'application/json' });
          await fetch('/api/conversations/' + encodeURIComponent(cData.id) + '/messages', {
            method: 'POST',
            credentials: 'same-origin',
            headers: mHeaders,
            body: JSON.stringify({ body: intro })
          });
        }

        closeModal(newChatModal);
        await loadConversations(cData.id);
      } catch (err) {
        showToast(err.message || 'Could not start conversation.');
      }
    });
  }

  if (submitReportBtn) {
    submitReportBtn.addEventListener('click', async function () {
      var reason = (reportReasonInput.value || '').trim();
      if (!reason) {
        showToast('Please enter a reason for reporting.');
        reportReasonInput.focus();
        return;
      }
      try {
        var headers = await csrfHeaders();
        var formData = new FormData();
        formData.append('concern', 'Chat Message');
        formData.append('description', reason + ' (Message: ' + reportedTarget.body + ')');
        formData.append('reported_user_identifier', reportedTarget.participantName || 'Participant');
        formData.append('anonymous', 'true');
        formData.append('reporter_role', 'client');

        var res = await fetch('/api/reports', {
          method: 'POST',
          credentials: 'same-origin',
          headers: headers,
          body: formData
        });
        var data = await res.json();
        if (!res.ok) {
          showToast(data.error || 'Could not submit report.');
          return;
        }
        closeModal(reportModal);
        showToast('Message reported successfully');
      } catch (err) {
        showToast(err.message || 'Could not submit report.');
      }
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    loadConversations();
  });
})();
