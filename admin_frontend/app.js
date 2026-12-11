const $ = selector => document.querySelector(selector);
let csrf = '';
let activeRows = [];
let columns = [];
let draft = null;
let page = 0;
let visits = [];
let locked = false;
const PAGE_SIZE = 50;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}
function showNotice(text = '', error = false) {
  $('#notice').textContent = text;
  $('#notice').hidden = !text;
  $('#notice').className = error ? 'notice error' : 'notice';
}
function signInScreen() {
  csrf = ''; activeRows = []; visits = []; draft = null;
  $('#catalog-body').replaceChildren(); $('#visit-list').replaceChildren(); $('#activity-list').replaceChildren();
  $('#versions').replaceChildren(); $('#dashboard').hidden = true; $('#login-screen').hidden = false;
}
async function api(path, options = {}) {
  const response = await fetch('/api/admin' + path, {
    ...options, credentials: 'same-origin',
    headers: {'Content-Type': 'application/json', 'X-Admin-CSRF': csrf, ...options.headers},
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && path !== '/login') signInScreen();
    const detail = Array.isArray(data.detail) ? data.detail.map(d => d.msg).join('; ') : data.detail;
    throw new Error(detail || `Request failed (${response.status}). Please try again.`);
  }
  return data;
}
async function action(button, work) {
  if (locked) return;
  locked = true;
  const text = button.textContent;
  button.disabled = true; button.textContent = 'One moment…';
  showNotice();
  try { await work(); }
  catch (error) { showNotice(error.message, true); }
  finally { locked = false; button.disabled = false; button.textContent = text; $('#publish').disabled = !draft || !$('#reviewed').checked; }
}
async function view(name) {
  if (locked) return;
  document.querySelectorAll('.view').forEach(section => { section.hidden = section.id !== 'view-' + name; });
  document.querySelectorAll('.nav-button').forEach(button => {
    button.classList.toggle('active', button.dataset.view === name);
    if (button.dataset.view === name) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  showNotice();
  try {
    if (name === 'catalog' && !draft) await loadCatalog();
    if (name === 'settings') await loadSettings();
    if (name === 'visits') await loadVisits();
    if (name === 'activity') await loadActivity();
  } catch (error) { showNotice(error.message, true); }
}
function filteredRows() {
  const query = $('#catalog-search').value.toLowerCase().trim();
  return activeRows.filter(row => !query || row.join(' ').toLowerCase().includes(query));
}
function renderTable() {
  const rows = filteredRows();
  page = Math.min(page, Math.max(0, Math.ceil(rows.length / PAGE_SIZE) - 1));
  const header = node('tr');
  columns.forEach(column => header.append(node('th', column)));
  $('#catalog-head').replaceChildren(header);
  const fragment = document.createDocumentFragment();
  rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).forEach(row => {
    const tr = node('tr'); row.forEach(value => tr.append(node('td', value || '—'))); fragment.append(tr);
  });
  $('#catalog-body').replaceChildren(fragment);
  $('#catalog-count').textContent = rows.length ? `${page * PAGE_SIZE + 1}–${Math.min((page + 1) * PAGE_SIZE, rows.length)} of ${rows.length} phones` : 'No matching phones';
  $('#previous').disabled = page === 0;
  $('#next').disabled = (page + 1) * PAGE_SIZE >= rows.length;
}
async function loadCatalog() {
  const data = await api('/catalog');
  activeRows = data.rows; columns = data.columns; page = 0;
  $('#catalog-meta').textContent = `${data.row_count} products · ${data.company_count} companies · ${data.version}`;
  $('#table-title').textContent = 'Active catalog'; $('#draft-banner').hidden = true; draft = null;
  renderTable(); await loadVersions();
}
function showDraft(data) {
  draft = data; activeRows = data.rows; columns = data.columns; page = 0;
  $('#catalog-search').value = '';
  $('#draft-banner').hidden = false; $('#reviewed').checked = false; $('#publish').disabled = true;
  $('#table-title').textContent = 'Catalog preview';
  $('#draft-summary').textContent = `${data.row_count} products · ${data.company_count} companies · ${data.added} added · ${data.removed} removed · ${data.missing_fields} rows with missing fields.`;
  document.querySelectorAll('.view').forEach(section => { section.hidden = section.id !== 'view-catalog'; });
  document.querySelectorAll('.nav-button').forEach(button => {
    button.classList.toggle('active', button.dataset.view === 'catalog');
    if (button.dataset.view === 'catalog') button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current');
  });
  renderTable(); $('#draft-banner').scrollIntoView({block: 'start'});
}
async function loadVersions() {
  const data = await api('/versions');
  $('#versions').replaceChildren();
  if (!data.length) $('#versions').append(node('p', 'Previous published versions will appear here.'));
  data.forEach(version => {
    const row = node('div', undefined, 'version');
    const detail = node('div', version.version);
    detail.append(node('small', version.published_at ? new Date(version.published_at).toLocaleString('en-IN') : 'Previous catalog'));
    const restore = node('button', 'Restore'); restore.type = 'button';
    restore.addEventListener('click', () => {
      if (!confirm('Restore this catalog and its pricing settings?')) return;
      action(restore, async () => { await api('/versions/' + encodeURIComponent(version.version) + '/activate', {method: 'POST'}); await loadCatalog(); showNotice('Previous catalog restored. The agent will refresh within 30 seconds.'); });
    });
    row.append(detail, restore); $('#versions').append(row);
  });
}
function bandRow(target, limit = '', value = '', category = false) {
  const row = node('div', undefined, 'band-row');
  const amount = node('input'); amount.type = 'number'; amount.min = '1'; amount.max = '10000000'; amount.step = '1'; amount.required = true; amount.value = limit; amount.setAttribute('aria-label', 'Upper price limit in rupees');
  const input = node('input'); input.type = category ? 'text' : 'number'; input.required = true; input.value = value;
  input.setAttribute('aria-label', category ? 'Category label' : 'Discount percent');
  if (category) input.maxLength = 60; else { input.min = '0'; input.max = '100'; input.step = '.01'; }
  const remove = node('button', '×'); remove.type = 'button'; remove.setAttribute('aria-label', 'Remove band'); remove.addEventListener('click', () => row.remove());
  row.append(amount, input, remove); $(target).append(row);
}
async function loadSettings() {
  const data = await api('/settings');
  $('#discount-bands').replaceChildren(); $('#category-bands').replaceChildren();
  data.discount_bands.forEach(([limit, value]) => bandRow('#discount-bands', limit, value));
  data.category_bands.forEach(([limit, value]) => bandRow('#category-bands', limit, value, true));
  $('#default-discount').value = data.default_discount_percent;
  $('#default-category').value = data.default_category;
  $('#visit-delay').value = data.visit_delay_minutes;
}
function readBands(target, category = false) {
  return [...$(target).querySelectorAll('.band-row')].map(row => {
    const fields = row.querySelectorAll('input');
    return [Number(fields[0].value), category ? fields[1].value.trim() : Number(fields[1].value)];
  });
}
async function loadVisits() {
  const data = await api('/visits'); visits = data.visits; renderVisits();
}
function renderVisits() {
  const query = $('#visit-search').value.toLowerCase().trim();
  const matching = visits.filter(record => JSON.stringify(record).toLowerCase().includes(query));
  $('#visit-list').replaceChildren();
  if (!matching.length) $('#visit-list').append(node('p', 'No visits found.', 'empty'));
  matching.forEach(record => {
    const card = node('article', undefined, 'visit-card');
    card.append(node('h2', record.name));
    const when = record.scheduled_visit_at ? new Date(record.scheduled_visit_at).toLocaleString('en-IN', {timeZone: 'Asia/Kolkata'}) + ' IST' : 'No visit time';
    card.append(node('div', [record.interested_company, record.interested_model].filter(Boolean).join(' · ') + '\n' + record.address + '\n' + when, 'details'));
    card.append(node('span', (record.status || 'visit_scheduled').replaceAll('_', ' '), 'status'));
    const controls = node('div', undefined, 'actions');
    [['visited', 'Mark visited'], ['cancelled', 'Cancel visit'], ['visit_scheduled', 'Mark scheduled']].forEach(([status, label]) => {
      if (record.status === status) return;
      const button = node('button', label); button.type = 'button';
      button.addEventListener('click', () => action(button, async () => {
        await api('/visits/' + encodeURIComponent(record.customer_id), {method: 'POST', body: JSON.stringify({status})});
        await loadVisits(); showNotice('Visit updated.');
      })); controls.append(button);
    }); card.append(controls); $('#visit-list').append(card);
  });
}
async function loadActivity() {
  const data = await api('/activity'); $('#activity-list').replaceChildren();
  if (!data.length) $('#activity-list').append(node('p', 'Published updates will appear here.', 'empty'));
  data.forEach(entry => {
    const row = node('div', undefined, 'activity-entry');
    const details = node('div', entry.action);
    details.append(node('small', `${entry.username} · ${new Date(entry.timestamp).toLocaleString('en-IN')}`));
    if (entry.version) details.append(node('small', entry.version));
    row.append(details); $('#activity-list').append(row);
  });
}
async function openDashboard(session) {
  csrf = session.csrf; $('#account').textContent = session.username;
  $('#login-screen').hidden = true; $('#dashboard').hidden = false;
  $('#password').value = ''; await view('catalog');
}
$('#login-form').addEventListener('submit', async event => {
  event.preventDefault(); const button = event.submitter; button.disabled = true; $('#login-error').textContent = '';
  try { await openDashboard(await api('/login', {method: 'POST', body: JSON.stringify({username: $('#username').value.trim(), password: $('#password').value})})); }
  catch (error) { $('#login-error').textContent = error.message; }
  finally { button.disabled = false; }
});
$('#logout').addEventListener('click', () => action($('#logout'), async () => { await api('/logout', {method: 'POST'}); signInScreen(); }));
document.querySelectorAll('.nav-button').forEach(button => button.addEventListener('click', () => view(button.dataset.view)));
$('#upload-form').addEventListener('submit', event => {
  event.preventDefault(); action(event.submitter, async () => {
    const file = $('#catalog-file').files[0];
    if (!file || file.size > 2000000 || !/\.(csv|txt)$/i.test(file.name)) throw new Error('Choose a CSV or TXT file up to 2 MB.');
    showNotice(file.name.toLowerCase().endsWith('.txt') ? 'Extracting your catalog. This may take a minute. Keep this page open.' : 'Validating your catalog…');
    showDraft(await api('/catalog/preview', {method: 'POST', body: JSON.stringify({kind: /\.csv$/i.test(file.name) ? 'csv' : 'text', content: await file.text()})}));
    showNotice('Preview ready. The active catalog has not changed.');
  });
});
$('#settings-form').addEventListener('submit', event => {
  event.preventDefault(); action(event.submitter, async () => {
    showDraft(await api('/settings/preview', {method: 'POST', body: JSON.stringify({
      discount_bands: readBands('#discount-bands'), default_discount_percent: Number($('#default-discount').value),
      category_bands: readBands('#category-bands', true), default_category: $('#default-category').value.trim(),
      visit_delay_minutes: Number($('#visit-delay').value),
    })})); showNotice('Review the recalculated catalog, then publish to apply these settings.');
  });
});
$('#reviewed').addEventListener('change', () => { $('#publish').disabled = !draft || !$('#reviewed').checked; });
$('#publish').addEventListener('click', () => action($('#publish'), async () => {
  if (!draft || !$('#reviewed').checked) return;
  await api('/catalog/publish', {method: 'POST', body: JSON.stringify({draft_id: draft.draft_id})});
  await loadCatalog(); showNotice('Published. The agent will refresh the new catalog and settings within 30 seconds.');
}));
$('#discard').addEventListener('click', async () => { if (locked) return; draft = null; try { await loadCatalog(); showNotice('Preview discarded. The active catalog was not changed.'); } catch (e) { showNotice(e.message, true); } });
$('#refresh-catalog').addEventListener('click', () => action($('#refresh-catalog'), loadCatalog));
$('#catalog-search').addEventListener('input', () => { page = 0; renderTable(); });
$('#visit-search').addEventListener('input', renderVisits);
$('#previous').addEventListener('click', () => { page--; renderTable(); });
$('#next').addEventListener('click', () => { page++; renderTable(); });
$('#add-discount').addEventListener('click', () => bandRow('#discount-bands'));
$('#add-category').addEventListener('click', () => bandRow('#category-bands', '', '', true));
(async () => {
  try { await openDashboard(await api('/session')); }
  catch (error) { signInScreen(); if (error.message !== 'Please sign in.') $('#login-error').textContent = error.message; }
})();
