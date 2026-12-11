const messages = document.querySelector('#messages');
const conversation = document.querySelector('#conversation');
const composer = document.querySelector('#composer');
const input = document.querySelector('#message-input');
const send = document.querySelector('#send');
const reset = document.querySelector('#reset');
const thinking = document.querySelector('#thinking');
const thinkingLabel = document.querySelector('#thinking-label');
const notice = document.querySelector('#notice');
const connection = document.querySelector('#connection-label');
const suggestions = document.querySelector('#suggestions');
let socket;
let busy = false;
let reconnectTimer;
const forms = new Map();

function scrollToBottom() { conversation.scrollTop = conversation.scrollHeight; }
function showNotice(text = '') { notice.textContent = text; notice.hidden = !text; }
function updateComposer() {
  const connected = socket?.readyState === WebSocket.OPEN;
  send.disabled = !connected || busy || !input.value.trim();
  reset.disabled = !connected || busy;
  input.disabled = busy;
  thinking.hidden = !busy;
  suggestions.querySelectorAll('button').forEach(button => { button.disabled = !connected || busy; });
}
function textWithLinks(element, text) {
  const pattern = /https:\/\/[^\s<>]+/g;
  let offset = 0;
  for (const match of text.matchAll(pattern)) {
    const url = match[0].replace(/[).,;]+$/, '');
    element.append(document.createTextNode(text.slice(offset, match.index)));
    const link = document.createElement('a');
    link.href = url; link.textContent = url; link.target = '_blank'; link.rel = 'noopener noreferrer';
    element.append(link);
    offset = match.index + url.length;
  }
  element.append(document.createTextNode(text.slice(offset)));
}
function addMessage(role, text) {
  const row = document.createElement('div'); row.className = `message ${role}`;
  if (role === 'assistant') {
    const avatar = document.createElement('span'); avatar.className = 'mini-avatar'; avatar.textContent = 'm.'; row.append(avatar);
  }
  const body = document.createElement('div'); body.className = 'message-body';
  const label = document.createElement('div'); label.className = 'message-label'; label.textContent = role === 'user' ? 'You' : 'Metro Mobiles';
  const bubble = document.createElement('div'); bubble.className = 'bubble'; textWithLinks(bubble, text);
  body.append(label, bubble); row.append(body); messages.append(row); scrollToBottom();
}
function addVisitForm(event) {
  if (forms.has(event.request_id)) return;
  const hi = event.language === 'hinglish';
  const card = document.createElement('section'); card.className = 'visit-card';
  const eyebrow = document.createElement('div'); eyebrow.className = 'card-eyebrow'; eyebrow.textContent = hi ? 'STORE PAR MILTE HAIN' : 'LET’S MEET IN STORE';
  const title = document.createElement('h3'); title.textContent = hi ? 'Aapki visit plan karte hain.' : 'Your next phone is a visit away.';
  const intro = document.createElement('p');
  intro.textContent = hi ? `Aap ${event.delay_minutes} minutes baad Metro Mobile par aaiye aur amazing offers explore kijiye.` : `Visit Metro Mobile after ${event.delay_minutes} minutes to see the phone and explore amazing in-store offers.`;
  const detail = document.createElement('div'); detail.className = 'visit-detail';
  const time = new Date(event.suggested_visit_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
  detail.textContent = [event.company, event.model, `${time} IST`].filter(Boolean).join(' · ');
  const form = document.createElement('form');
  const nameLabel = document.createElement('label'); nameLabel.textContent = hi ? 'Aapka naam' : 'Your name';
  const name = document.createElement('input'); name.required = true; name.maxLength = 150; name.autocomplete = 'name'; name.name = 'name'; name.id = `name-${event.request_id}`; nameLabel.htmlFor = name.id;
  const addressLabel = document.createElement('label'); addressLabel.textContent = hi ? 'Aapka address' : 'Your address';
  const address = document.createElement('textarea'); address.required = true; address.maxLength = 1000; address.autocomplete = 'street-address'; address.name = 'address'; address.rows = 2; address.id = `address-${event.request_id}`; addressLabel.htmlFor = address.id;
  const buttons = document.createElement('div'); buttons.className = 'form-buttons';
  const submit = document.createElement('button'); submit.type = 'submit'; submit.className = 'primary-button'; submit.textContent = hi ? 'Visit schedule kijiye ↗' : 'Schedule my visit ↗';
  const cancel = document.createElement('button'); cancel.type = 'button'; cancel.className = 'text-button'; cancel.textContent = hi ? 'Abhi nahi' : 'Not now';
  const privacy = document.createElement('p'); privacy.className = 'form-privacy'; privacy.textContent = hi ? 'Main aapki visit ke liye aapka naam aur address save karunga. Koi payment zaroori nahi hai.' : 'Your name and address will be saved for your store visit. No payment is needed.';
  const status = document.createElement('div'); status.className = 'form-state'; status.setAttribute('role', 'status');
  buttons.append(submit, cancel); form.append(nameLabel, name, addressLabel, address, buttons, privacy); card.append(eyebrow, title, intro, detail, form, status); messages.append(card);
  const entry = { card, form, status, hi, submitted: false }; forms.set(event.request_id, entry);
  const respond = consent => {
    if (entry.submitted) return;
    if (socket?.readyState !== WebSocket.OPEN) { showNotice('Reconnecting. Please try again in a moment.'); return; }
    if (consent && (!name.value.trim() || !address.value.trim())) { showNotice(hi ? 'Please naam aur address bhariye.' : 'Please enter your name and address.'); form.reportValidity(); return; }
    socket.send(JSON.stringify({ type: 'visit_form_response', request_id: event.request_id, consent, name: consent ? name.value.trim() : '', address: consent ? address.value.trim() : '' }));
    entry.submitted = true;
    form.querySelectorAll('input,textarea,button').forEach(field => { field.disabled = true; });
    status.textContent = consent ? (hi ? 'Aapki visit schedule ho rahi hai…' : 'Scheduling your visit…') : (hi ? 'Koi baat nahi, aap phir bhi store aa sakte hain.' : 'No problem. You’re still welcome to visit.');
  };
  form.addEventListener('submit', e => { e.preventDefault(); respond(true); }); cancel.addEventListener('click', () => respond(false));
  thinking.hidden = true; scrollToBottom();
}
function handleEvent(event) {
  switch (event.type) {
    case 'ready': busy = event.busy; updateComposer(); if (!busy) { thinkingLabel.textContent = 'One moment…'; input.focus(); } break;
    case 'user': suggestions.hidden = true; showNotice(); addMessage('user', event.text); break;
    case 'assistant': addMessage('assistant', event.text); break;
    case 'progress': thinkingLabel.textContent = event.message; thinking.hidden = false; scrollToBottom(); break;
    case 'visit_form': addVisitForm(event); break;
    case 'form_closed': {
      const entry = forms.get(event.request_id);
      if (entry) {
        entry.form.querySelectorAll('input,textarea,button').forEach(field => { field.disabled = true; });
        if (event.expired) entry.status.textContent = entry.hi ? 'Form ka time khatam ho gaya. Dobara visit plan kar sakte hain.' : 'This form has expired. You can ask to plan your visit again.';
      }
      break;
    }
    case 'visit_scheduled': {
      const entry = forms.get(event.request_id);
      if (entry) {
        const time = new Date(event.scheduled_visit_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' });
        entry.status.textContent = entry.hi ? `Aapki visit ${time} IST ke liye schedule ho gayi hai. Thank you!` : `Your visit is scheduled for ${time} IST. Thank you!`;
        entry.form.hidden = true;
      }
      break;
    }
    case 'error': showNotice(event.message); break;
  }
}
async function loadSession() {
  const response = await fetch('/api/session'); if (!response.ok) throw new Error('Unable to load chat');
  const data = await response.json();
  messages.replaceChildren(); forms.clear();
  addMessage('assistant', data.greeting);
  data.messages.forEach(message => addMessage(message.role, message.text));
  busy = data.busy; suggestions.hidden = data.messages.length > 0;
}
function connect() {
  socket = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/api/chat`);
  socket.addEventListener('open', () => { connection.textContent = 'Here to help'; showNotice(); updateComposer(); });
  socket.addEventListener('message', message => { try { handleEvent(JSON.parse(message.data)); } catch { showNotice('Something went wrong. Please try again.'); } });
  socket.addEventListener('close', () => {
    connection.textContent = 'Reconnecting…'; updateComposer();
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(async () => { try { await loadSession(); connect(); } catch { connect(); } }, 2000);
  });
  socket.addEventListener('error', () => { connection.textContent = 'Reconnecting…'; });
}
function sendMessage(text) {
  if (busy || socket?.readyState !== WebSocket.OPEN || !text.trim()) return;
  socket.send(JSON.stringify({ type: 'chat', message: text.trim() }));
  busy = true; updateComposer(); input.value = ''; input.style.height = 'auto';
}
composer.addEventListener('submit', event => { event.preventDefault(); sendMessage(input.value); });
input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = `${Math.min(input.scrollHeight, 130)}px`; updateComposer(); });
input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); sendMessage(input.value); } });
suggestions.querySelectorAll('button').forEach(button => button.addEventListener('click', () => sendMessage(button.dataset.prompt)));
reset.addEventListener('click', async () => {
  if (busy) return;
  reset.disabled = true;
  try {
    const response = await fetch('/api/session/reset', { method: 'POST' });
    if (!response.ok) throw new Error();
    await loadSession(); showNotice(); updateComposer(); input.focus();
  } catch { showNotice('I couldn’t start a new chat right now. Please try again.'); updateComposer(); }
});
(async () => { try { await loadSession(); connect(); } catch { showNotice('Unable to connect. Please refresh to try again.'); connection.textContent = 'Offline'; } })();
