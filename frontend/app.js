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
const welcome = document.querySelector('#welcome');
const API_BASE = (window.METRO_API_BASE_URL || "").replace(/\/$/, "");
const SESSION_KEY = `metro-session:${API_BASE || location.origin}`;
let sessionToken = localStorage.getItem(SESSION_KEY) || "";
let connected = false;
let pendingForm = false;
let busy = false;

const forms = new Map();

function scrollToBottom() { conversation.scrollTop = conversation.scrollHeight; }
function showNotice(text = '') { notice.textContent = text; notice.hidden = !text; }
function updateComposer() {
  send.disabled = !connected || busy || pendingForm || !input.value.trim();
  reset.disabled = !connected || busy;
  input.disabled = busy || pendingForm;
  thinking.hidden = !busy;
  suggestions.querySelectorAll('button').forEach(button => { button.disabled = !connected || busy || pendingForm; });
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
function addMessage(role, text, images = []) {
  const row = document.createElement('div'); row.className = `message ${role}`;
  if (role === 'assistant') {
    const avatar = document.createElement('span'); avatar.className = 'mini-avatar'; avatar.textContent = 'm.'; row.append(avatar);
  }
  const body = document.createElement('div'); body.className = 'message-body';
  const label = document.createElement('div'); label.className = 'message-label'; label.textContent = role === 'user' ? 'You' : 'Metro Mobiles';
  const bubble = document.createElement('div'); bubble.className = 'bubble'; textWithLinks(bubble, text);
  body.append(label, bubble);
  if (role === 'assistant' && images.length) {
    const gallery = document.createElement('div'); gallery.className = 'phone-photos';
    const seen = new Set();
    images.forEach(photo => {
      if (!/^\/api\/images\/[a-f0-9]{64}$/.test(photo.url) || seen.has(photo.id)) return;
      seen.add(photo.id);
      const card = document.createElement('figure'); card.className = 'phone-photo';
      const image = document.createElement('img'); image.src = API_BASE + photo.url; image.alt = photo.alt || photo.label;
      image.loading = 'lazy'; image.decoding = 'async'; image.referrerPolicy = 'no-referrer';
      image.addEventListener('load', scrollToBottom, {once: true});
      image.addEventListener('error', () => { image.hidden = true; }, {once: true});
      const caption = document.createElement('figcaption');
      const name = document.createElement('span'); name.textContent = photo.label; caption.append(name);
      try {
        const url = new URL(photo.source_url);
        if (url.protocol === 'https:' && ['amazon.in', 'flipkart.com'].some(domain => url.hostname === domain || url.hostname.endsWith('.' + domain))) {
          const source = document.createElement('a'); source.href = url.href; source.textContent = `Photo: ${photo.retailer}`;
          source.target = '_blank'; source.rel = 'noopener noreferrer'; caption.append(source);
        }
      } catch {}
      card.append(image, caption); gallery.append(card);
    });
    if (gallery.childElementCount) body.append(gallery);
  }
  row.append(body); messages.append(row); scrollToBottom();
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
  pendingForm = true;
  const respond = async consent => {
    if (entry.submitted || busy) return;
    if (consent && (!name.value.trim() || !address.value.trim())) { form.reportValidity(); return; }
    entry.submitted = true;
    form.querySelectorAll('input,textarea,button').forEach(field => { field.disabled = true; });
    status.textContent = hi ? 'Ek moment…' : 'One moment…';
    try {
      const data = await api('/api/visits', {method: 'POST', body: JSON.stringify({request_id: event.request_id, consent, name: consent ? name.value.trim() : '', address: consent ? address.value.trim() : ''})});
      form.hidden = true; status.textContent = ''; pendingForm = false; addMessage('assistant', data.text); showNotice();
    } catch (error) {
      entry.submitted = false;
      form.querySelectorAll('input,textarea,button').forEach(field => { field.disabled = false; });
      status.textContent = error.message;
      if (error.status === 410) { form.hidden = true; pendingForm = false; }
    }
    updateComposer();
  };
  form.addEventListener('submit', e => { e.preventDefault(); respond(true); }); cancel.addEventListener('click', () => respond(false));
  thinking.hidden = true; scrollToBottom();
}
async function api(path, options = {}) {
  const response = await fetch(API_BASE + path, {...options, credentials: 'include', headers: {'Content-Type': 'application/json', 'X-Metro-Session': sessionToken, ...options.headers}});
  const data = await response.json();
  if (!response.ok) { const error = new Error(typeof data.detail === 'string' ? data.detail : 'Please check your details and try again.'); error.status = response.status; throw error; }
  return data;
}
async function loadSession() {
  const data = await api('/api/session');
  sessionToken = data.session_token; localStorage.setItem(SESSION_KEY, sessionToken);
  messages.replaceChildren(); forms.clear(); pendingForm = false;
  addMessage('assistant', data.greeting);
  data.messages.forEach(message => addMessage(message.role, message.text, message.images || []));
  if (data.visit_form) addVisitForm(data.visit_form);
  busy = false; connected = true; suggestions.hidden = data.messages.length > 0;
  welcome.hidden = data.messages.length > 0;
  connection.textContent = 'Here to help'; updateComposer();
}
async function sendMessage(text) {
  if (busy || pendingForm || !connected || !text.trim()) return;
  const message = text.trim(); busy = true; suggestions.hidden = true; welcome.hidden = true; showNotice();
  addMessage('user', message); input.value = ''; input.style.height = 'auto'; updateComposer();
  try {
    const data = await api('/api/chat', {method: 'POST', body: JSON.stringify({message})});
    addMessage('assistant', data.text, data.images || []);
    if (data.visit_form) addVisitForm(data.visit_form);
  } catch (error) { showNotice(error.message); }
  finally { busy = false; updateComposer(); if (matchMedia('(pointer: fine)').matches && !pendingForm) input.focus(); }
}
composer.addEventListener('submit', event => { event.preventDefault(); sendMessage(input.value); });
input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = `${Math.min(input.scrollHeight, 130)}px`; updateComposer(); });
input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); sendMessage(input.value); } });
suggestions.querySelectorAll('button').forEach(button => button.addEventListener('click', () => sendMessage(button.dataset.prompt)));
reset.addEventListener('click', async () => {
  if (busy) return;
  reset.disabled = true;
  try {
    await api('/api/session/reset', {method: 'POST'});
    await loadSession(); showNotice(); updateComposer(); if (matchMedia('(pointer: fine)').matches) input.focus();
  } catch { showNotice('I couldn’t start a new chat right now. Please try again.'); updateComposer(); }
});
(async () => { try { await loadSession(); } catch { showNotice('Unable to connect. Please refresh to try again.'); connection.textContent = 'Offline'; } })();

// Keep the composer above the software keyboard, including iOS Safari.
function updateViewport() {
  const viewport = window.visualViewport;
  if (viewport && viewport.scale === 1) {
    document.documentElement.style.setProperty('--app-height', `${viewport.height}px`);
  } else {
    document.documentElement.style.removeProperty('--app-height');
  }
}
window.visualViewport?.addEventListener('resize', updateViewport);
window.addEventListener('resize', updateViewport);
updateViewport();
