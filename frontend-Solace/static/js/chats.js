(function () {
  'use strict';

  var layout = document.getElementById('chat-layout');
  var currentUserId = layout ? Number(layout.getAttribute('data-user-id')) : null;
  var normalContactsList = document.getElementById('normal-contacts-list');
  var sessionContactsList = document.getElementById('session-contacts-list');
  var messagesBox = document.getElementById('chat-messages-box');
  var activeTitle = document.getElementById('active-chat-title');
  var activeSubtitle = document.getElementById('active-chat-subtitle');
  var activeAvatarWrap = document.getElementById('active-chat-avatar-wrap');
  var activeAvatar = document.getElementById('active-chat-avatar');
  var activeDot = document.getElementById('active-chat-dot');
  var activeSessionBadge = document.getElementById('active-session-badge');
  var activeVideoBtn = document.getElementById('active-video-btn');
  var demoUnlockBtn = document.getElementById('demo-unlock-btn');
  var lockedSessionsNote = document.getElementById('locked-sessions-note');
  var chatForm = document.getElementById('chat-input-form');
  var chatInput = document.getElementById('chat-message-input');
  var newChatBtn = document.getElementById('new-chat-btn');
  var newChatModal = document.getElementById('new-chat-modal');
  var newChatForm = document.getElementById('new-chat-form');
  var newChatName = document.getElementById('new-chat-input-name');
  var newChatIntro = document.getElementById('new-chat-input-intro');
  var suggestionsBox = document.getElementById('new-chat-suggestions');
  var reportModal = document.getElementById('report-modal');
  var reportPreview = document.getElementById('report-modal-msg-preview');
  var reportReasonInput = document.getElementById('report-reason-input');
  var submitReportBtn = document.getElementById('submit-report-btn');
  var toastEl = document.getElementById('toast-notification');
  var toastMsg = document.getElementById('toast-message');

  var conversations = [];
  var lockedSessions = [];
  var demoUnlock = new URLSearchParams(window.location.search).get('demo_unlock') === '1';
  var rawRequestedConvId = new URLSearchParams(window.location.search).get('conversation_id');
  var requestedConversationId = rawRequestedConvId ? Number(rawRequestedConvId) : null;
  var activeConversationId = null;
  var reportedTarget = { participantName: '', body: '' };
  var latestCandidates = [];
  var selectedCandidate = null;
  var searchCounter = 0;

  function withDemoQuery(url) {
    if (!demoUnlock) return url;
    return url + (url.indexOf('?') === -1 ? '?' : '&') + 'demo_unlock=1';
  }

  function updateDemoButton() {
    if (!demoUnlockBtn) return;
    demoUnlockBtn.classList.toggle('is-active', demoUnlock);
    demoUnlockBtn.setAttribute('aria-pressed', demoUnlock ? 'true' : 'false');
    demoUnlockBtn.textContent = demoUnlock ? 'Demo Unlock: On' : 'Demo Unlock';
  }

  function initialsFor(name) {
    var clean = String(name || '').replace(/^(dr|mr|mrs|ms)\.?\s+/i, '').trim();
    if (!clean) return '?';
    var parts = clean.split(/\s+/);
    if (parts.length >= 2) {
      return (parts[0].charAt(0) + parts[1].charAt(0)).toUpperCase();
    }
    return clean.slice(0, 2).toUpperCase();
  }

  function letterFor(name) {
    return initialsFor(name);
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

  function renderContactGroup(container, list, emptyText) {
    if (!container) return;
    container.textContent = '';
    if (!list.length) {
      var empty = document.createElement('p');
      empty.className = 'contacts-empty';
      empty.textContent = emptyText;
      container.appendChild(empty);
      return;
    }

    list.forEach(function (conv) {
      var pill = document.createElement('div');
      pill.className = 'contact-pill' + (conv.id === activeConversationId ? ' is-active' : '');
      pill.setAttribute('data-contact-id', String(conv.id));

      var avatarWrap = document.createElement('div');
      avatarWrap.className = 'chat-avatar-wrap';

      var avatar = document.createElement('div');
      avatar.className = 'avatar avatar-sm';
      avatar.textContent = letterFor(conv.participant.name);

      var dot = document.createElement('span');
      dot.className = 'chat-presence-dot' + (conv.participant.is_online ? ' is-online' : '');

      avatarWrap.appendChild(avatar);
      avatarWrap.appendChild(dot);

      var textCol = document.createElement('div');
      textCol.className = 'contact-text-col';

      var nameSpan = document.createElement('span');
      nameSpan.className = 'contact-name';
      nameSpan.textContent = conv.participant.name;
      textCol.appendChild(nameSpan);

      if (conv.category === 'session' && conv.appointment) {
        var metaSpan = document.createElement('span');
        metaSpan.className = 'contact-meta';
        metaSpan.textContent = conv.appointment.date + ' · ' + conv.appointment.time;
        textCol.appendChild(metaSpan);
      }

      pill.appendChild(avatarWrap);
      pill.appendChild(textCol);
      pill.addEventListener('click', function () {
        selectConversation(conv.id);
      });
      container.appendChild(pill);
    });
  }

  function renderContacts() {
    var normalList = conversations.filter(function (c) { return c.category !== 'session'; });
    var sessionList = conversations.filter(function (c) { return c.category === 'session'; });

    renderContactGroup(normalContactsList, normalList, 'No peer chats yet.');
    renderContactGroup(sessionContactsList, sessionList, 'No active sessions right now.');

    if (lockedSessionsNote) {
      if (lockedSessions.length && !demoUnlock) {
        var first = lockedSessions[0];
        var label = lockedSessions.length === 1 ? '1 booked session' : lockedSessions.length + ' booked sessions';
        lockedSessionsNote.textContent = label + ' locked until scheduled time (next: ' + first.participant_name + ' · ' + first.date + ' ' + first.time + ').';
        lockedSessionsNote.hidden = false;
      } else {
        lockedSessionsNote.hidden = true;
      }
    }

    if (!conversations.length) {
      activeTitle.textContent = 'No conversation selected';
      if (activeSubtitle) activeSubtitle.textContent = '';
      if (activeAvatarWrap) activeAvatarWrap.hidden = true;
      if (activeSessionBadge) activeSessionBadge.hidden = true;
      if (activeVideoBtn) activeVideoBtn.hidden = true;
      messagesBox.textContent = '';
    }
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

      if (!isSent) {
        var msgAvatar = document.createElement('div');
        msgAvatar.className = 'avatar-xs msg-avatar';
        msgAvatar.textContent = letterFor(peerName);
        row.appendChild(msgAvatar);
      }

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
      if (activeAvatar) activeAvatar.textContent = letterFor(conv.participant.name);
      if (activeDot) activeDot.classList.toggle('is-online', Boolean(conv.participant.is_online));
      if (activeAvatarWrap) activeAvatarWrap.hidden = false;
      if (activeSubtitle) {
        var statusText = conv.participant.is_online ? 'Online' : 'Offline';
        activeSubtitle.textContent = (conv.participant.title ? conv.participant.title + ' · ' : '') + statusText;
      }
      if (activeSessionBadge) {
        if (conv.category === 'session' && conv.appointment) {
          var badgeText = (conv.appointment.session_type || 'Session') + ' · ' + conv.appointment.date + ' ' + conv.appointment.time;
          if (conv.appointment.demo_unlocked) {
            badgeText += ' · Demo Unlocked';
          }
          activeSessionBadge.textContent = badgeText;
          activeSessionBadge.hidden = false;
        } else if (conv.category === 'session') {
          activeSessionBadge.textContent = 'Booked Session';
          activeSessionBadge.hidden = false;
        } else {
          activeSessionBadge.hidden = true;
        }
      }
      if (activeVideoBtn) {
        if (conv.category === 'session' && conv.appointment && conv.appointment.video_url) {
          activeVideoBtn.href = conv.appointment.video_url;
          activeVideoBtn.hidden = false;
        } else {
          activeVideoBtn.hidden = true;
        }
      }
    } else if (activeVideoBtn) {
      activeVideoBtn.hidden = true;
    }
    renderContacts();

    var res = await fetch(withDemoQuery('/api/conversations/' + encodeURIComponent(conversationId) + '/messages'), {
      credentials: 'same-origin'
    });
    if (!res.ok) {
      var errData = {};
      try { errData = await res.json(); } catch (e) {}
      showToast(errData.error || 'Could not load messages.');
      return;
    }
    var data = await res.json();
    renderMessages(data.messages || [], conv ? conv.participant.name : 'Participant');
  }

  async function loadConversations(selectId) {
    var res = await fetch(withDemoQuery('/api/conversations'), { credentials: 'same-origin' });
    if (!res.ok) {
      showToast('Could not load conversations.');
      return;
    }
    var data = await res.json();
    conversations = data.conversations || [];
    lockedSessions = data.locked_sessions || [];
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

  function renderSuggestions(items) {
    if (!suggestionsBox) return;
    suggestionsBox.textContent = '';
    if (!items.length) {
      var empty = document.createElement('div');
      empty.className = 'candidate-empty';
      empty.textContent = 'No matching people found.';
      suggestionsBox.appendChild(empty);
      suggestionsBox.hidden = false;
      return;
    }

    items.forEach(function (item) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'candidate-item' + (selectedCandidate && selectedCandidate.id === item.id ? ' is-selected' : '');
      btn.setAttribute('role', 'option');

      var avatarWrap = document.createElement('div');
      avatarWrap.className = 'chat-avatar-wrap';

      var av = document.createElement('div');
      av.className = 'avatar-sm';
      av.textContent = letterFor(item.name);

      var dot = document.createElement('span');
      dot.className = 'chat-presence-dot' + (item.is_online ? ' is-online' : '');

      avatarWrap.appendChild(av);
      avatarWrap.appendChild(dot);

      var info = document.createElement('div');
      info.className = 'candidate-info';

      var nameEl = document.createElement('span');
      nameEl.className = 'candidate-name';
      nameEl.textContent = item.name;

      var subEl = document.createElement('span');
      subEl.className = 'candidate-sub';
      subEl.textContent = item.subtitle + ' · ' + (item.is_online ? 'Online' : 'Offline');

      info.appendChild(nameEl);
      info.appendChild(subEl);

      btn.appendChild(avatarWrap);
      btn.appendChild(info);

      btn.addEventListener('click', function () {
        selectedCandidate = item;
        newChatName.value = item.name;
        suggestionsBox.hidden = true;
      });
      suggestionsBox.appendChild(btn);
    });
    suggestionsBox.hidden = false;
  }

  async function fetchCandidates(query) {
    var token = ++searchCounter;
    try {
      var res = await fetch('/api/conversations/candidates?q=' + encodeURIComponent(query || ''), {
        credentials: 'same-origin'
      });
      if (!res.ok || token !== searchCounter) return;
      var data = await res.json();
      latestCandidates = data.candidates || [];
      renderSuggestions(latestCandidates);
    } catch (err) {
      console.error('Candidate search failed:', err);
    }
  }

  if (newChatName) {
    newChatName.addEventListener('focus', function () {
      fetchCandidates(newChatName.value.trim());
    });
    newChatName.addEventListener('input', function () {
      selectedCandidate = null;
      fetchCandidates(newChatName.value.trim());
    });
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
        var res = await fetch(withDemoQuery('/api/conversations/' + encodeURIComponent(activeConversationId) + '/messages'), {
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
      selectedCandidate = null;
      latestCandidates = [];
      newChatName.value = '';
      newChatIntro.value = '';
      if (suggestionsBox) suggestionsBox.hidden = true;
      openModal(newChatModal);
      fetchCandidates('');
      newChatName.focus();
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
        var match = selectedCandidate;
        if (!match) {
          var qRes = await fetch('/api/conversations/candidates?q=' + encodeURIComponent(query), {
            credentials: 'same-origin'
          });
          var qData = await qRes.json();
          var list = qData.candidates || [];
          var lower = query.toLowerCase();
          match = list.find(function (u) {
            return String(u.id) === query || u.name.toLowerCase() === lower;
          }) || list[0];
        }
        if (!match) {
          showToast('No matching person found for "' + query + '".');
          return;
        }

        var headers = await csrfHeaders({ 'Content-Type': 'application/json' });
        var cRes = await fetch('/api/conversations', {
          method: 'POST',
          credentials: 'same-origin',
          headers: headers,
          body: JSON.stringify({ peer_id: match.id })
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

  if (demoUnlockBtn) {
    demoUnlockBtn.addEventListener('click', function () {
      demoUnlock = !demoUnlock;
      updateDemoButton();
      loadConversations(activeConversationId);
      showToast(demoUnlock
        ? 'Demo Unlock enabled: confirmed booked sessions previewed.'
        : 'Demo Unlock disabled: strict appointment window enforced.');
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    updateDemoButton();
    loadConversations(requestedConversationId).then(function () {
      if (requestedConversationId && activeConversationId !== requestedConversationId) {
        if (lockedSessions.length && !demoUnlock) {
          showToast('This session chat is locked until 10 minutes before the scheduled appointment.');
        }
      }
    });
  });
})();
