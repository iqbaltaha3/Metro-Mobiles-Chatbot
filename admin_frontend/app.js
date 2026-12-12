const $ = selector => document.querySelector(selector);
let csrf = '';
let activeRows = [];
let columns = [];
let draft = null;
let page = 0;
let visits = [];
let locked = false;
const compactCatalog = matchMedia('(max-width: 900px)');
function catalogPageSize() { return compactCatalog.matches ? 12 : 50; }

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
  $('#catalog-body').replaceChildren(); $('#catalog-cards').replaceChildren(); $('#visit-list').replaceChildren(); $('#activity-list').replaceChildren();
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
  window.scrollTo({top: 0, left: 0, behavior: 'instant'});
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
  const pageSize = catalogPageSize();
  page = Math.min(page, Math.max(0, Math.ceil(rows.length / pageSize) - 1));
  const header = node('tr');
  columns.forEach(column => header.append(node('th', column)));
  $('#catalog-head').replaceChildren(header);
  const fragment = document.createDocumentFragment();
  rows.slice(page * pageSize, (page + 1) * pageSize).forEach(row => {
    const tr = node('tr'); row.forEach((value, index) => {
      const column = columns[index];
      const cell = node('td', value || '—');
      if (column === 'model name') cell.className = 'model-cell';
      if (column === 'discounted price') cell.className = 'selling-cell';
      if (column === 'price') cell.className = 'listed-cell';
      if (column === 'category' && value) { cell.replaceChildren(node('span', value, 'category-badge')); }
      tr.append(cell);
    }); fragment.append(tr);
  });
  $('#catalog-body').replaceChildren(fragment);
  renderCatalogCards(rows.slice(page * pageSize, (page + 1) * pageSize));
  $('#catalog-count').textContent = rows.length ? `${page * pageSize + 1}–${Math.min((page + 1) * pageSize, rows.length)} of ${rows.length} phones` : 'No matching phones';
  $('#previous').disabled = page === 0;
  $('#next').disabled = (page + 1) * pageSize >= rows.length;
}
function renderCatalogCards(rows) {
  const fragment = document.createDocumentFragment();
  rows.forEach(row => {
    const product = Object.fromEntries(columns.map((column, index) => [column, row[index]]));
    const card = node('article', undefined, 'catalog-phone');
    const header = node('div', undefined, 'catalog-phone-header');
    const name = node('div', undefined, 'catalog-phone-name');
    name.append(node('p', product.company || 'Company not specified'), node('h3', product['model name'] || 'Unnamed model'));
    const price = node('div', undefined, 'catalog-phone-price');
    const amount = product['discounted price'];
    const money = value => value && Number.isFinite(Number(value))
      ? new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR', maximumFractionDigits: 2}).format(Number(value)) : '—';
    price.append(node('span', 'Selling price'), node('strong', money(amount)));
    header.append(name, price); card.append(header);
    const details = node('dl');
    columns.forEach(column => {
      if (['company', 'model name', 'discounted price'].includes(column)) return;
      const entry = node('div', undefined, column === 'accessories if included' ? 'wide' : '');
      const label = {'ram': 'RAM', 'storage': 'Storage', 'price': 'Listed price', 'accessories if included': 'Accessories', 'category': 'Category'}[column] || column;
      let value = product[column] || '—';
      if (column === 'price') value = money(product[column]);
      else if (['ram', 'storage'].includes(column) && /^\d+$/.test(value)) value += ' GB';
      entry.append(node('dt', label), node('dd', value)); details.append(entry);
    });
    card.append(details); fragment.append(card);
  });
  if (!rows.length) fragment.append(node('p', 'No matching phones.', 'empty'));
  $('#catalog-cards').replaceChildren(fragment);
}
compactCatalog.addEventListener('change', () => { page = 0; renderTable(); });

function updateCatalogOverview(data, preview = false) {
  $('#overview-products').textContent = data.row_count.toLocaleString('en-IN');
  $('#overview-brands').textContent = data.company_count.toLocaleString('en-IN');
  $('#overview-status').textContent = preview ? 'Draft' : data.row_count ? 'Live' : 'Empty';
  $('#overview-status-hint').textContent = preview ? 'Awaiting your review' : data.row_count ? 'Published catalog' : 'No products yet';
  $('.metric-status').classList.toggle('is-draft', preview);
}
async function loadCatalog() {
  const data = await api('/catalog');
  activeRows = data.rows; columns = data.columns; page = 0;
  updateCatalogOverview(data);
  $('#catalog-meta').textContent = `${data.row_count} products · ${data.company_count} companies · ${data.version}`;
  $('#table-title').textContent = 'Active catalog'; $('#draft-banner').hidden = true; draft = null;
  renderTable(); await loadVersions();
}
function showDraft(data) {
  draft = data; activeRows = data.rows; columns = data.columns; page = 0;
  updateCatalogOverview(data, true);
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
  const row = node('div', undefined, category ? 'band-row category-band' : 'band-row');
  const amount = node('input'); amount.type = 'number'; amount.min = '1'; amount.max = '10000000'; amount.step = '1'; amount.required = true; amount.value = limit; amount.setAttribute('aria-label', 'Upper price limit in rupees'); amount.inputMode = 'numeric';
  const input = node('input'); input.type = category ? 'text' : 'number'; input.required = true; input.value = value;
  input.setAttribute('aria-label', category ? 'Category label' : 'Discount percent');
  if (category) input.maxLength = 60; else { input.min = '0'; input.max = '100'; input.step = '.01'; input.inputMode = 'decimal'; }
  const remove = node('button', '×'); remove.type = 'button'; remove.setAttribute('aria-label', 'Remove band'); remove.addEventListener('click', () => row.remove());
  const amountLabel = node('label'); amountLabel.append(node('span', 'Up to ₹'), amount);
  const valueLabel = node('label'); valueLabel.append(node('span', category ? 'Category' : 'Discount %'), input);
  row.append(amountLabel, valueLabel, remove); $(target).append(row);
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
    const statusTone = record.status === 'cancelled' ? 'status-cancelled' : record.status === 'visited' ? 'status-visited' : 'status-scheduled';
    card.append(node('span', (record.status || 'visit_scheduled').replaceAll('_', ' '), 'status ' + statusTone));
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
$('#catalog-form').addEventListener('submit', event => {
  event.preventDefault(); action(event.submitter, async () => {
    const content = $('#catalog-text').value.trim();
    if (!content) throw new Error('Paste your catalog before creating a preview.');
    if (new TextEncoder().encode(content).length > 2000000) throw new Error('Your pasted catalog is too large. Please keep it under 2 MB.');
    showNotice('Preparing your catalog preview. This may take a minute. Keep this page open.');
    showDraft(await api('/catalog/preview', {method: 'POST', body: JSON.stringify({kind: 'text', content})}));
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
function changeCatalogPage(direction) {
  page += direction; renderTable();
  const target = compactCatalog.matches ? $('#catalog-cards') : $('.catalog-desktop');
  target.scrollTop = 0;
  target.scrollIntoView({block: 'start'});
}
$('#previous').addEventListener('click', () => changeCatalogPage(-1));
$('#next').addEventListener('click', () => changeCatalogPage(1));
$('#add-discount').addEventListener('click', () => bandRow('#discount-bands'));
$('#add-category').addEventListener('click', () => bandRow('#category-bands', '', '', true));
(async () => {
  try { await openDashboard(await api('/session')); }
  catch (error) { signInScreen(); if (error.message !== 'Please sign in.') $('#login-error').textContent = error.message; }
})();
