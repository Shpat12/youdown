/* YouDown web app — vanilla JS, no build step. */
(() => {
'use strict';

// ------------------------------------------------------------------ helpers
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const I = (n, c) => window.icon(n, c);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function fmtBytes(n) {
  if (!n && n !== 0) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i >= 2 ? n.toFixed(n < 10 ? 2 : 1) : Math.round(n)) + ' ' + u[i];
}
function fmtDur(s) {
  if (!s && s !== 0) return '';
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(x).padStart(2, '0');
}
function fmtEta(s) {
  if (s == null) return '';
  if (s < 60) return s + 's left';
  if (s < 3600) return Math.floor(s / 60) + 'm ' + (s % 60) + 's left';
  return Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm left';
}
function fmtViews(n) {
  if (!n) return '';
  if (n >= 1e9) return (n / 1e9).toFixed(1) + 'B views';
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M views';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K views';
  return n + ' views';
}
function fmtDate(d) {
  if (!d || d.length !== 8) return '';
  const dt = new Date(+d.slice(0, 4), +d.slice(4, 6) - 1, +d.slice(6, 8));
  return dt.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}
function timeAgo(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return 'just now';
  if (s < 3600) return Math.floor(s / 60) + ' min ago';
  if (s < 86400) return Math.floor(s / 3600) + ' h ago';
  return new Date(ts * 1000).toLocaleDateString();
}
const isUrl = (s) => /^https?:\/\//i.test(s.trim()) || /^([\w-]+\.)+[a-z]{2,}(:\d+)?(\/|$|\?)/i.test(s.trim());
const resLabel = (h) => ({ 4320: '8K', 2160: '4K', 1440: '2K', 1080: 'Full HD', 720: 'HD' }[h] || '');
const MODE_ICON = { video: 'video', audio: 'music', subtitles: 'captions', thumbnail: 'image' };
const KIND_ICON = { video: 'video', audio: 'music', subtitle: 'captions', image: 'image', file: 'inbox' };
const COMMON_LANGS = [['en', 'English'], ['es', 'Spanish'], ['fr', 'French'], ['de', 'German'], ['it', 'Italian'],
  ['pt', 'Portuguese'], ['ru', 'Russian'], ['ar', 'Arabic'], ['tr', 'Turkish'], ['sq', 'Albanian'], ['hi', 'Hindi'],
  ['ja', 'Japanese'], ['ko', 'Korean'], ['zh-Hans', 'Chinese'], ['nl', 'Dutch'], ['pl', 'Polish']];

// ------------------------------------------------------------------ state
const S = {
  authorized: false,
  local: false,
  status: null,
  settings: null,
  jobs: new Map(),
  library: [],
  devices: [],
  route: 'download',
  input: '',
  analysis: null,
  analyzing: false,
  error: '',
  opts: null,
  plSel: new Set(),
  plFilter: '',
  libFilter: 'all',
  libQuery: '',
  connected: false,
  deviceId: localStorage.getItem('yd-device') || '',
  deviceName: localStorage.getItem('yd-device-name') || '',
  uploads: {},
  langFilter: '',
  bulk: !!localStorage.getItem('yd-bulk'),
  batches: new Map(),
  bulkText: '',
};

// ------------------------------------------------------------------ api
async function api(path, opts = {}) {
  const init = { method: opts.method || (opts.body ? 'POST' : 'GET'), headers: {}, credentials: 'same-origin' };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  if (res.status === 401) {
    S.authorized = false;
    render();
    throw new Error('Login required');
  }
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty */ }
  if (!res.ok) throw new Error((data && (data.detail || data.error)) || ('Request failed (' + res.status + ')'));
  return data;
}

// ------------------------------------------------------------------ toasts & modals
function toast(msg, type = 'info', opts = {}) {
  const box = $('#toasts');
  let el = opts.id ? document.getElementById('toast-' + opts.id) : null;
  const ic = { ok: 'check', err: 'alert', info: 'info' }[type] || 'info';
  const html = `<div class="ti">${I(opts.icon || ic, 'sm')}</div><div style="flex:1;min-width:0">${msg}</div>` +
    (opts.action ? `<button class="btn sm" data-toast-act>${esc(opts.action)}</button>` : '');
  if (!el) {
    el = document.createElement('div');
    if (opts.id) el.id = 'toast-' + opts.id;
    box.appendChild(el);
  }
  el.className = 'toast ' + type;
  el.innerHTML = html;
  if (opts.action) $('[data-toast-act]', el).onclick = () => { opts.onAction(); dismiss(); };
  clearTimeout(el._t);
  function dismiss() { el.classList.add('out'); setTimeout(() => el.remove(), 260); }
  if (!opts.sticky) el._t = setTimeout(dismiss, opts.duration || 3800);
  return dismiss;
}

function modal(html, { narrow = false, onClose } = {}) {
  const root = $('#modal-root');
  const back = document.createElement('div');
  back.className = 'modal-back';
  back.innerHTML = `<div class="modal ${narrow ? 'narrow' : ''}" role="dialog" aria-modal="true">${html}</div>`;
  root.appendChild(back);
  const close = () => {
    $$('video,audio', back).forEach((m) => m.pause());
    back.remove();
    document.removeEventListener('keydown', onKey);
    onClose && onClose();
  };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  document.addEventListener('keydown', onKey);
  back.addEventListener('click', (e) => { if (e.target === back || e.target.closest('[data-close]')) close(); });
  return { el: back, close };
}

function confirmBox(title, text, okLabel = 'Confirm', danger = false) {
  return new Promise((resolve) => {
    const m = modal(`<div class="modal-head"><h3>${esc(title)}</h3></div>
      <div class="modal-body"><p class="muted" style="margin-top:0">${esc(text)}</p>
      <div class="row" style="justify-content:flex-end;margin-top:18px">
        <button class="btn ghost" data-close>Cancel</button>
        <button class="btn ${danger ? 'danger' : 'primary'}" data-ok>${esc(okLabel)}</button></div></div>`,
    { narrow: true, onClose: () => resolve(false) });
    $('[data-ok]', m.el).onclick = () => { resolve(true); m.close(); };
  });
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (_) {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); ta.remove();
  }
  toast('Copied to clipboard', 'ok', { icon: 'copy' });
}

// ------------------------------------------------------------------ boot
async function boot() {
  try {
    const st = await api('/api/auth/state');
    S.authorized = st.authorized;
    S.local = st.local;
  } catch (_) { S.authorized = false; }
  if (!S.authorized) return render();
  await afterLogin();
}

async function afterLogin() {
  try {
    [S.status, S.settings] = await Promise.all([api('/api/status'), api('/api/settings')]);
  } catch (e) { return; }
  S.local = S.status.is_local;
  S.opts = defaultOpts();
  await registerDevice();
  connectEvents();
  api('/api/library').then((l) => { S.library = l; if (S.route === 'library') renderPage(); }).catch(() => {});
  handleShareTarget();
  if (window.isSecureContext && 'serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  render();
}

function guessDeviceName() {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return 'iPhone';
  if (/iPad/.test(ua)) return 'iPad';
  if (window.YouDownAndroid) return 'This phone';
  if (/Android/.test(ua)) return 'Android phone';
  if (/Windows/.test(ua)) return 'Windows PC';
  if (/Mac/.test(ua)) return 'Mac';
  return 'Browser';
}

async function registerDevice() {
  if (!S.deviceName) S.deviceName = isPC() ? 'This PC' : guessDeviceName();
  try {
    const d = await api('/api/devices/register', { body: { id: S.deviceId, name: S.deviceName } });
    S.deviceId = d.id;
    localStorage.setItem('yd-device', d.id);
    localStorage.setItem('yd-device-name', S.deviceName);
  } catch (_) { /* ignore */ }
}

function handleShareTarget() {
  const p = new URLSearchParams(location.search);
  const raw = p.get('url') || p.get('text') || p.get('title') || '';
  const m = raw.match(/https?:\/\/\S+/);
  if (m) {
    history.replaceState(null, '', '/#/download');
    S.route = 'download';
    S.input = m[0];
    setTimeout(() => analyze(m[0]), 50);
  }
}

// ------------------------------------------------------------------ live events
let es = null;
function connectEvents() {
  if (es) es.close();
  es = new EventSource('/api/events?device=' + encodeURIComponent(S.deviceId || ''));
  es.addEventListener('open', () => { S.connected = true; updateConn(); });
  es.addEventListener('error', async () => {
    S.connected = false; updateConn();
    try {
      const st = await (await fetch('/api/auth/state')).json();
      if (!st.authorized) { es.close(); S.authorized = false; render(); }
    } catch (_) { /* server down; EventSource retries */ }
  });
  const on = (name, fn) => es.addEventListener(name, (e) => { try { fn(JSON.parse(e.data)); } catch (err) { console.error(err); } });
  on('hello', (d) => {
    S.jobs = new Map(d.jobs.map((j) => [j.id, j]));
    S.status = d.status;
    S.devices = d.devices || [];
    S.batches = new Map((d.batches || []).map((b) => [b.id, b]));
    S.jobs.forEach(deliver);
    S.batches.forEach(deliverBatch);
    updateBadges();
    if (S.route === 'devices') renderDeviceList();
    if (S.route === 'queue') renderPage();
  });
  on('job', onJob);
  on('batch', (b) => {
    const prev = S.batches.get(b.id);
    S.batches.set(b.id, b);
    if (b.drive && b.drive.link && !(prev && prev.drive && prev.drive.link)) {
      toast(`<b>Google Drive folder ready</b><div class="small muted">${esc(b.name)} — anyone with the link can download</div>`, 'ok',
        { icon: 'cloud', duration: 10000, action: 'Copy link', onAction: () => copyText(b.drive.link) });
    }
    deliverBatch(b);
    if (S.route === 'queue') { const el = $('#batch-' + b.id); if (el) el.outerHTML = batchCard(b); else renderPage(true); }
  });
  on('batch_removed', (d) => { S.batches.delete(d.id); $('#batch-' + d.id)?.remove(); });
  on('job_removed', (d) => { S.jobs.delete(d.id); $('#job-' + d.id)?.remove(); updateBadges(); if (S.route === 'queue' && !S.jobs.size) renderPage(); });
  on('library', (d) => {
    if (d.action === 'add') S.library.unshift(d.item);
    else if (d.action === 'update') S.library = S.library.map((i) => (i.id === d.item.id ? d.item : i));
    else if (d.action === 'delete') S.library = S.library.filter((i) => i.id !== d.id);
    if (S.route === 'library') renderLibraryGrid();
  });
  on('tools', (d) => { if (S.status) S.status.tools = d; softRefresh(['settings']); updateFoot(); });
  on('libs', (d) => { if (S.status) S.status.libs = d; softRefresh(['settings']); updateFoot(); });
  on('tunnel', (d) => { if (S.status) S.status.tunnel = d; softRefresh(['devices']); updateFoot(); });
  on('app_update', (d) => { if (S.status) S.status.app_update = d; softRefresh(['settings', 'download']); });
  on('gdrive', (d) => { if (S.status) S.status.gdrive = d; softRefresh(['settings']); });
  on('settings', (d) => { S.settings = Object.assign(S.settings || {}, d); });
  on('devices', (d) => { S.devices = d; if (S.route === 'devices') renderDeviceList(); });
  on('incoming', onIncoming);
  on('gdrive_upload', onUpload);
}

function updateConn() {
  $$('[data-conn]').forEach((el) => { el.className = 'dot ' + (S.connected ? 'ok' : 'err'); });
}

function softRefresh(routes) {
  if (!routes.includes(S.route)) return;
  const a = document.activeElement;
  if (a && a.closest('.page') && /INPUT|TEXTAREA|SELECT/.test(a.tagName)) return;  // don't disturb typing
  if (S.route === 'download') { renderBanner(); return; }
  renderPage(true);
}

function onJob(j) {
  const prev = S.jobs.get(j.id);
  S.jobs.set(j.id, j);
  if (j.status === 'done' && (j.destinations || []).includes('device')) {
    deliver(j);
  } else if (j.status === 'done' && prev && prev.status !== 'done') {
    toast(`<b>Downloaded</b><div class="small muted" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(j.title)}</div>`,
      'ok', { action: 'Open', onAction: () => j.library_id && openItem(j.library_id) });
  } else if (j.status === 'error' && prev && prev.status !== 'error') {
    toast(`<b>Failed:</b> ${esc(j.title)}<div class="small muted">${esc(j.error).slice(0, 160)}</div>`, 'err', { duration: 7000 });
  }
  updateBadges();
  if (S.route === 'queue') {
    const el = $('#job-' + j.id);
    if (el) el.outerHTML = jobCard(j);
    else renderPage(true);
  }
}

// "Save to this device": when a job made by this browser is ready, the browser downloads it.
const delivered = new Set(JSON.parse(localStorage.getItem('yd-delivered') || '[]'));
// Inside the Android app, files are written by the app itself into Download/YouDown/<folder>
const AND = window.YouDownAndroid || null;
const absUrl = (u) => new URL(u, location.href).href;
window.ydAndroidSaved = (name, ok, msg) => {
  if (ok) toast(`Saved to <b>${esc(msg || 'Download/YouDown')}</b><div class="small muted">${esc(name)}</div>`, 'ok', { icon: 'download' });
  else toast(`Couldn't save ${esc(name)}: ${esc(msg)}`, 'err', { duration: 8000 });
};
function saveFile(href) {
  if (AND) { AND.save(absUrl(href), '', ''); return; }
  const a = document.createElement('a');
  a.href = href; a.download = ''; a.rel = 'noopener';
  document.body.appendChild(a); a.click(); a.remove();
}
function deliver(j) {
  if (!(j.destinations || [j.destination]).includes('device') || j.status !== 'done' || !j.outputs || !j.outputs.length) return;
  if (j.device_id !== S.deviceId || delivered.has(j.id)) return;
  const b = S.batches.get(j.batch_id);
  if (b && b.total > 1) return;  // part of a batch: saved together as a folder
  delivered.add(j.id);
  localStorage.setItem('yd-delivered', JSON.stringify(Array.from(delivered).slice(-500)));
  j.outputs.forEach((o, n) => setTimeout(() => saveFile(`/api/jobs/${j.id}/file/${o.index}`), n * 900));
  toast(`<b>Saving to this device</b><div class="small muted" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(j.title)}</div>`, 'ok', { icon: 'download' });
}

// ---- batches: save as a real folder, else ZIP or one by one
const safeName = (n) => (n || '').replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').replace(/^[ .]+|[ .]+$/g, '').slice(0, 120) || 'YouDown';
function batchFiles(b) {
  const out = [];
  (b.job_ids || []).forEach((id) => {
    const j = S.jobs.get(id);
    if (j && j.outputs) j.outputs.forEach((o) => out.push({ j, o }));
  });
  return out;
}

function deliverBatch(b) {
  if (!b || b.total < 2 || !b.finished || !b.files || !(b.destinations || []).includes('device')) return;
  if (b.device_id !== S.deviceId || delivered.has('b:' + b.id)) return;
  delivered.add('b:' + b.id);
  localStorage.setItem('yd-delivered', JSON.stringify(Array.from(delivered).slice(-500)));
  const m = modal(`<div class="modal-head"><div class="logo-mark">${I('folder')}</div><h3>“${esc(b.name)}” is ready</h3>
    <button class="btn icon ghost" data-close>${I('x')}</button></div>
    <div class="modal-body"><p class="muted" style="margin-top:0">${b.files} files${b.failed ? ` · ${b.failed} failed` : ''}. Save them as a folder on this device?</p>
    <div class="row wrap" style="justify-content:flex-end">
      <button class="btn" data-close>Later</button>
      <button class="btn primary" data-folder>${I('folder', 'sm')} Save as folder</button></div></div>`, { narrow: true });
  $('[data-folder]', m.el).onclick = () => { m.close(); saveBatch(b.id); };
}

// remembered parent folder (desktop Chrome/Edge), kept in IndexedDB
function idb(op, val) {
  return new Promise((resolve) => {
    try {
      const r = indexedDB.open('youdown', 1);
      r.onupgradeneeded = () => r.result.createObjectStore('kv');
      r.onsuccess = () => {
        const tx = r.result.transaction('kv', op === 'get' ? 'readonly' : 'readwrite');
        const st = tx.objectStore('kv');
        const q = op === 'get' ? st.get('dir') : st.put(val, 'dir');
        q.onsuccess = () => resolve(q.result);
        q.onerror = () => resolve(null);
      };
      r.onerror = () => resolve(null);
    } catch (_) { resolve(null); }
  });
}

async function pickParentDir(forceNew) {
  let dir = forceNew ? null : await idb('get');
  if (dir) {
    try {
      let p = await dir.queryPermission({ mode: 'readwrite' });
      if (p !== 'granted') p = await dir.requestPermission({ mode: 'readwrite' });
      if (p === 'granted') return dir;
    } catch (_) { /* pick again */ }
  }
  dir = await window.showDirectoryPicker({ id: 'youdown', mode: 'readwrite', startIn: 'downloads' });
  await idb('put', dir);
  return dir;
}

async function saveBatch(id, how) {
  const b = S.batches.get(id);
  if (!b) return;
  const files = batchFiles(b);
  if (!files.length) { toast('These files are no longer on the PC', 'err'); return; }
  if (!how && AND) {
    files.forEach(({ j, o }) => {
      let folder = safeName(b.name);
      if (j.playlist && safeName(j.playlist) !== safeName(b.name)) folder += '/' + safeName(j.playlist);
      AND.save(absUrl(`/api/jobs/${j.id}/file/${o.index}`), folder, o.name);
    });
    toast(`Saving ${files.length} files to <b>Download/YouDown/${esc(safeName(b.name))}</b>`, 'info', { icon: 'folder', duration: 6000 });
    return;
  }
  if (!how && window.showDirectoryPicker) {
    try {
      const parent = await pickParentDir();
      const root = await parent.getDirectoryHandle(safeName(b.name), { create: true });
      let n = 0;
      for (const { j, o } of files) {
        toast(`Saving “${esc(b.name)}” folder… <b>${n + 1}/${files.length}</b>`, 'info', { id: 'fold-' + id, sticky: true, icon: 'folder' });
        let dir = root;
        if (j.playlist && safeName(j.playlist) !== safeName(b.name)) dir = await root.getDirectoryHandle(safeName(j.playlist), { create: true });
        const fh = await dir.getFileHandle(o.name, { create: true });
        const res = await fetch(`/api/jobs/${j.id}/file/${o.index}`);
        if (!res.ok) throw new Error('download failed (' + res.status + ')');
        await res.body.pipeTo(await fh.createWritable());
        n++;
      }
      toast(`Saved the folder <b>${esc(b.name)}</b> (${n} files)`, 'ok', { id: 'fold-' + id, icon: 'folder', duration: 6000 });
      return;
    } catch (e) {
      $('#toast-fold-' + id)?.remove();
      if (e.name === 'AbortError') { /* cancelled the picker: fall through to the choice */ } else console.warn(e);
    }
  }
  if (!how) {
    const m = modal(`<div class="modal-head"><h3>How should “${esc(b.name)}” be saved?</h3><button class="btn icon ghost" data-close>${I('x')}</button></div>
      <div class="modal-body"><p class="muted" style="margin-top:0">${window.showDirectoryPicker ? 'The folder could not be saved.' : 'This browser can\'t create folders.'} Choose instead:</p>
      <div class="action-grid" style="grid-template-columns:1fr 1fr">
        <button class="btn" data-how="zip">${I('inbox')}One ZIP file<span class="tiny dim">${esc(safeName(b.name))}.zip</span></button>
        <button class="btn" data-how="files">${I('download')}One by one<span class="tiny dim">${files.length} files in Downloads</span></button>
      </div></div>`, { narrow: true });
    m.el.addEventListener('click', (e) => { const x = e.target.closest('[data-how]'); if (x) { m.close(); saveBatch(id, x.dataset.how); } });
    return;
  }
  if (how === 'zip') { saveFile(`/api/batches/${id}/zip`); return; }
  files.forEach(({ j, o }, n) => setTimeout(() => {
    const a = document.createElement('a');
    const nm = `${safeName(b.name)} - ${o.name}`;
    a.href = `/api/jobs/${j.id}/file/${o.index}?name=${encodeURIComponent(nm)}`;
    a.download = nm;
    document.body.appendChild(a); a.click(); a.remove();
  }, n * 900));
  toast(`Downloading ${files.length} files — allow "multiple downloads" if the browser asks`, 'info', { icon: 'download', duration: 7000 });
}

function batchCard(b) {
  const files = batchFiles(b).length;
  const pct = b.total ? Math.round(((b.done + b.failed) / b.total) * 100) : 0;
  const drive = b.drive || {};
  return `<div class="job batch" id="batch-${b.id}">
    <div class="thumb" style="display:grid;place-items:center;background:var(--grad);color:#fff">${I('folder', 'lg')}</div>
    <div style="min-width:0">
      <div class="row" style="gap:8px"><span class="mode-tag">${I('layers', 'sm')} ${b.total} items</span><div class="title">${esc(b.name)}</div></div>
      <div class="stage"><span>${b.finished ? `<span class="status-done">✓ ${b.done} done</span>` : `${b.done + b.failed} of ${b.total} finished`}</span>
        ${b.failed ? `<span class="status-error">${b.failed} failed</span>` : ''}
        ${drive.link ? `<span>${I('cloud', 'sm')} Drive folder ready</span>` : drive.error ? `<span class="status-error">Drive: ${esc(drive.error)}</span>` : ''}</div>
      ${b.finished ? '' : `<div class="progress"><i style="width:${pct}%"></i></div>`}
    </div>
    <div class="acts row wrap" style="gap:6px;justify-content:flex-end">
      ${files ? `<button class="btn sm primary" data-act="batch-folder" data-id="${b.id}">${I('folder', 'sm')} Save folder</button>
        <button class="btn sm" data-act="batch-zip" data-id="${b.id}" title="Download everything as one ZIP">ZIP</button>
        <button class="btn sm" data-act="batch-files" data-id="${b.id}" title="Download the files one by one">${I('download', 'sm')}</button>` : ''}
      ${drive.link ? `<a class="btn sm" href="${esc(drive.link)}" target="_blank" rel="noopener">${I('external', 'sm')} Drive</a>
        <button class="btn sm ghost" data-act="copy" data-v="${esc(drive.link)}" title="Copy the share link">${I('copy', 'sm')}</button>` : ''}
    </div></div>`;
}

function activeCount() {
  let n = 0;
  S.jobs.forEach((j) => { if (['queued', 'running', 'processing'].includes(j.status)) n++; });
  return n;
}

function updateBadges() {
  const n = activeCount();
  $$('[data-badge="queue"]').forEach((b) => { b.textContent = n; b.classList.toggle('hidden', !n); });
  document.title = n ? `(${n}) YouDown` : 'YouDown';
}

// ------------------------------------------------------------------ incoming files / uploads
function onIncoming(d) {
  const it = d.item;
  if (navigator.vibrate) navigator.vibrate([60, 40, 60]);
  const m = modal(`<div class="modal-head"><div class="logo-mark">${I('inbox')}</div><h3>${esc(d.from)} sent you a file</h3>
    <button class="btn icon ghost" data-close>${I('x')}</button></div>
    <div class="modal-body">
      <div class="row" style="gap:14px;align-items:flex-start">
        <div class="thumb" style="width:140px">${thumbImg(it)}</div>
        <div style="min-width:0"><b>${esc(it.title)}</b><div class="small muted">${esc(it.file.name)} · ${fmtBytes(it.file.size)}</div></div>
      </div>
      <div class="row wrap" style="margin-top:18px;justify-content:flex-end">
        <button class="btn" data-play>${I('play')} Play</button>
        <a class="btn primary" href="${fileUrl(it, true)}" download data-close>${I('download')} Save to this device</a>
      </div></div>`, { narrow: true });
  $('[data-play]', m.el).onclick = () => { m.close(); openItem(it.id, it); };
}

function onUpload(u) {
  S.uploads[u.item_id] = u;
  const id = 'up-' + u.item_id;
  if (u.status === 'uploading') {
    toast(`Uploading to Google Drive… <b>${u.progress}%</b><div class="small muted">${esc(u.name)}</div>`, 'info', { id, sticky: true, icon: 'cloud' });
  } else if (u.status === 'done') {
    toast(`Uploaded to Google Drive<div class="small muted">${esc(u.name)}</div>`, 'ok', {
      id, icon: 'cloud', duration: 8000, action: 'Open', onAction: () => window.open(u.link, '_blank'),
    });
  } else {
    toast(`Drive upload failed: ${esc(u.error)}`, 'err', { id, duration: 8000 });
  }
}

// ------------------------------------------------------------------ rendering: shell
const NAV = [
  ['download', 'Download', 'download'],
  ['queue', 'Queue', 'layers'],
  ['library', 'Library', 'grid'],
  ['devices', 'Devices', 'phone'],
  ['settings', 'Settings', 'settings'],
];

function render() {
  const app = $('#app');
  if (!S.authorized) { app.innerHTML = loginView(); bindLogin(); return; }
  if (!S.status) { app.innerHTML = '<div class="boot"><div class="logo-mark big">' + I('download') + '</div></div>'; return; }
  app.innerHTML = `
  <div class="shell">
    <aside class="sidebar">
      <a class="brand" href="#/download"><span class="logo-mark">${I('download')}</span>YouDown</a>
      ${NAV.map(([r, label, ic]) => `<a class="nav-item" data-nav="${r}" href="#/${r}">${I(ic)}<span>${label}</span>${r === 'queue' ? '<span class="badge hidden" data-badge="queue">0</span>' : ''}</a>`).join('')}
      <div class="sidebar-foot" id="sidefoot"></div>
    </aside>
    <div class="main">
      <header class="topbar">
        <a class="brand" href="#/download"><span class="logo-mark">${I('download')}</span>YouDown</a>
        <span class="spacer"></span>
        <span class="dot" data-conn title="Connection"></span>
        <button class="btn icon ghost" data-act="theme" aria-label="Toggle theme">${I(themeIcon())}</button>
      </header>
      <main id="page"></main>
    </div>
    <nav class="bottomnav">
      ${NAV.map(([r, label, ic]) => `<a data-nav="${r}" href="#/${r}">${I(ic)}<span>${label}</span>${r === 'queue' ? '<span class="badge hidden" data-badge="queue">0</span>' : ''}</a>`).join('')}
    </nav>
  </div>`;
  updateFoot();
  renderPage();
  updateBadges();
  updateConn();
}

function isPC() { return S.local && !window.YouDownAndroid; }

function themeIcon() { return document.documentElement.dataset.theme === 'dark' ? 'sun' : 'moon'; }

function updateFoot() {
  const f = $('#sidefoot');
  if (!f || !S.status) return;
  const t = S.status.tunnel || {};
  const libs = S.status.libs || {};
  const yv = (libs.installed || {})['yt-dlp'] || '?';
  const tools = S.status.tools || {};
  const toolBusy = Object.values(tools).find((x) => x.state === 'downloading' || x.state === 'installing');
  f.innerHTML = `
    ${toolBusy ? `<div class="status-pill"><span class="loader" style="width:12px;height:12px;border-width:2px"></span>Installing ${esc(toolBusy.label)} ${toolBusy.progress ? Math.round(toolBusy.progress) + '%' : ''}</div>` : ''}
    <a class="status-pill" href="#/devices"><span class="dot ${t.status === 'on' ? 'ok live' : t.status === 'starting' ? 'warn live' : ''}"></span>
      ${t.status === 'on' ? 'Online from anywhere' : t.status === 'starting' ? 'Going online…' : 'Local network only'}</a>
    <a class="status-pill" href="#/settings"><span class="dot ${libs.checking ? 'warn live' : 'ok'}" data-conn></span>
      <span>yt-dlp <span class="mono">${esc(yv)}</span>${libs.checking ? ' · checking…' : ''}</span></a>
    <div class="row">
      <button class="btn ghost sm" data-act="theme" style="flex:1">${I(themeIcon(), 'sm')} Theme</button>
      ${!S.local ? `<button class="btn ghost sm" data-act="logout" title="Log out">${I('logout', 'sm')}</button>` : ''}
    </div>`;
  updateConn();
}

function renderPage(keepScroll) {
  const page = $('#page');
  if (!page) return;
  $$('[data-nav]').forEach((a) => a.classList.toggle('active', a.dataset.nav === S.route));
  const y = window.scrollY;
  const fn = { download: pageDownload, queue: pageQueue, library: pageLibrary, devices: pageDevices, settings: pageSettings }[S.route] || pageDownload;
  page.innerHTML = `<div class="page">${fn()}</div>`;
  if (keepScroll) window.scrollTo(0, y); else window.scrollTo(0, 0);
  if (S.route === 'download') afterDownloadRender();
}

window.addEventListener('hashchange', () => {
  S.route = (location.hash.replace(/^#\/?/, '') || 'download').split('?')[0];
  if (S.authorized && S.status) renderPage();
});

// ------------------------------------------------------------------ login
function loginView() {
  return `<div class="login"><div class="card">
    <div class="logo-mark big" style="margin:0 auto 18px;animation:none">${I('lock')}</div>
    <h2 style="font-size:22px">Enter PIN</h2>
    <p class="muted small" style="margin:6px 0 0">Find the PIN in YouDown on your PC, under <b>Devices</b>.</p>
    <form id="login-form">
      <div class="pin-inputs"><input id="pin" class="input" inputmode="numeric" autocomplete="one-time-code" maxlength="12"
        style="width:100%;height:60px;text-align:center;font-size:28px;letter-spacing:.4em;font-weight:800" placeholder="••••••" autofocus></div>
      <div id="login-err" class="small" style="color:var(--err);min-height:20px;margin-bottom:8px"></div>
      <button class="btn primary lg block" type="submit">Unlock</button>
    </form></div></div>`;
}

function bindLogin() {
  const f = $('#login-form');
  if (!f) return;
  const pin = $('#pin');
  pin.addEventListener('input', () => { pin.value = pin.value.replace(/\D/g, ''); });
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await api('/api/auth/login', { body: { pin: pin.value } });
      S.authorized = true;
      await afterLogin();
    } catch (err) {
      $('#login-err').textContent = err.message;
      pin.select();
    }
  });
}

// ------------------------------------------------------------------ download page
const OPT_KEYS = ['mode', 'quality', 'container', 'codec', 'include_audio', 'subs_on', 'subs', 'thumb_embed', 'thumb_save',
  'thumb_format', 'metadata', 'audio_format', 'audio_quality', 'destinations'];
function savedOpts() {
  try { return JSON.parse(localStorage.getItem('yd-opts') || '{}'); } catch (_) { return {}; }
}
function rememberOpts() {
  if (!S.opts) return;
  const o = {};
  OPT_KEYS.forEach((k) => { o[k] = S.opts[k]; });
  localStorage.setItem('yd-opts', JSON.stringify(o));
}
function defaultOpts() {
  const base = baseOpts();
  const saved = savedOpts();
  OPT_KEYS.forEach((k) => { if (saved[k] !== undefined && saved[k] !== null) base[k] = saved[k]; });
  base.subs = Object.assign(baseOpts().subs, saved.subs || {});
  if (!saved.destinations && saved.destination) base.destinations = [saved.destination];
  if (!Array.isArray(base.destinations) || !base.destinations.length) base.destinations = ['device'];
  return base;
}
function baseOpts() {
  const s = S.settings || {};
  return {
    destinations: [s.save_to || 'device'],
    mode: s.default_mode || 'video',
    quality: s.default_quality || '1080',
    format_id: null,
    format_has_audio: false,
    container: s.video_container || 'mp4',
    codec: s.video_codec || 'auto',
    include_audio: true,
    subs_on: !!s.embed_subs,
    subs: { langs: (s.subtitle_langs || ['en']).slice(), auto: true, embed: true, save: false, format: s.subtitle_format || 'srt' },
    thumb_embed: s.embed_thumbnail !== false,
    thumb_save: false,
    thumb_format: 'jpg',
    metadata: s.embed_metadata !== false,
    audio_format: s.audio_format || 'mp3',
    audio_quality: s.audio_quality || '320',
  };
}

function renderBanner() {
  const b = $('#banner');
  if (!b) return;
  const u = S.status && S.status.app_update;
  if (u && u.available) {
    b.innerHTML = `<div class="banner">${I('spark')}<div style="flex:1"><b>YouDown ${esc(u.latest)} is available</b><div class="small muted">You have ${esc(u.current)}.</div></div>
      ${S.local && u.asset ? `<button class="btn primary sm" data-act="app-update">${u.status === 'downloading' ? `Downloading ${Math.round(u.progress)}%` : 'Update now'}</button>` : `<a class="btn sm" target="_blank" rel="noopener" href="${esc(u.url)}">Download</a>`}</div>`;
  } else b.innerHTML = '';
}

function pageDownload() {
  return `
    <div id="banner"></div>
    <section class="hero">
      <h1>Download <span class="grad-text">anything</span>,<br>in any quality.</h1>
      <p>Videos up to 8K, music in MP3/FLAC, subtitles and whole playlists. Paste a link or search.</p>
      <div class="seg" style="margin-top:24px">
        <button type="button" class="${S.bulk ? '' : 'on'}" data-act="bulk-mode" data-v="0">${I('link', 'sm')}One link</button>
        <button type="button" class="${S.bulk ? 'on' : ''}" data-act="bulk-mode" data-v="1">${I('list', 'sm')}Bulk: many links & songs</button>
      </div>
      ${S.bulk ? `
      <form class="urlbar bulkbar" id="bulk-form" autocomplete="off">
        <textarea id="bulk" rows="6" placeholder="Paste many links or song names — one per line.&#10;Videos, songs and playlists can be mixed; playlists are expanded.&#10;&#10;https://youtube.com/watch?v=…&#10;https://youtube.com/playlist?list=…&#10;Adele - Hello">${esc(S.bulkText)}</textarea>
        <div class="row" style="width:100%">
          <button type="button" class="btn ghost" data-act="paste-bulk">${I('clipboard')}<span>Paste</span></button>
          <span class="spacer"></span>
          <span class="small dim" id="bulk-count">${bulkCount()}</span>
          <button type="submit" class="btn primary" ${S.analyzing ? 'disabled' : ''}>${S.analyzing ? '<span class="loader"></span>' : I('list')}<span>${S.analyzing ? 'Loading' : 'Load all'}</span></button>
        </div>
      </form>` : `
      <form class="urlbar" id="url-form" autocomplete="off" style="margin-top:14px">
        ${I('link')}
        <input id="url" type="text" inputmode="url" placeholder="Paste a YouTube link or type to search…" value="${esc(S.input)}" enterkeyhint="go">
        <button type="button" class="btn ghost" data-act="paste">${I('clipboard')}<span>Paste</span></button>
        <button type="submit" class="btn primary" ${S.analyzing ? 'disabled' : ''}>${S.analyzing ? '<span class="loader"></span>' : I('search')}<span>${S.analyzing ? 'Loading' : 'Go'}</span></button>
      </form>`}
      <div class="hint-chips"><span>YouTube</span><span>YouTube Music</span><span>Playlists</span><span>Shorts</span><span>+1000 other sites</span></div>
    </section>
    <div id="result">${resultHTML()}</div>`;
}

function bulkCount() {
  const n = (S.bulkText || '').split(/\n+/).map((x) => x.trim()).filter(Boolean).length;
  return n ? n + ' line' + (n > 1 ? 's' : '') : '';
}

function afterDownloadRender() {
  renderBanner();
  const f = $('#url-form');
  if (f) {
    f.addEventListener('submit', (e) => {
      e.preventDefault();
      const v = $('#url').value;
      if ((v.match(/https?:\/\//g) || []).length > 1) { S.bulk = true; S.bulkText = v.replace(/\s+(?=https?:\/\/)/g, '\n'); renderPage(true); analyzeBulk(S.bulkText); return; }
      analyze(v);
    });
    $('#url').addEventListener('input', (e) => { S.input = e.target.value; });
  }
  const b = $('#bulk-form');
  if (b) {
    b.addEventListener('submit', (e) => { e.preventDefault(); analyzeBulk($('#bulk').value); });
    $('#bulk').addEventListener('input', (e) => { S.bulkText = e.target.value; $('#bulk-count').textContent = bulkCount(); });
  }
}

async function analyzeBulk(text) {
  S.bulkText = text || '';
  if (!S.bulkText.trim()) { toast('Paste some links or song names first', 'err'); return; }
  S.analyzing = true; S.error = ''; S.analysis = null;
  rerenderResult(true);
  const btn = $('#bulk-form button[type=submit]');
  if (btn) { btn.disabled = true; btn.innerHTML = '<span class="loader"></span><span>Loading</span>'; }
  try {
    const data = await api('/api/bulk', { body: { text: S.bulkText } });
    if (S.opts) rememberOpts();
    S.opts = defaultOpts();
    S.analysis = data;
    S.plSel = new Set(data.entries.map((e) => e.index));
    S.plFilter = '';
    if (!data.entries.length) S.error = data.errors.map((x) => x.line + ': ' + x.error).join('\n') || 'Nothing found';
  } catch (e) { S.error = e.message; }
  S.analyzing = false;
  rerenderResult(true);
  if (btn) { btn.disabled = false; btn.innerHTML = I('list') + '<span>Load all</span>'; }
}

function resultHTML() {
  if (S.analyzing) {
    return `<div class="card result"><div class="media-head"><div class="thumb skel"></div>
      <div class="stack"><div class="skel" style="height:26px;width:80%"></div><div class="skel" style="height:16px;width:40%"></div>
      <div class="skel" style="height:44px;width:100%;margin-top:20px"></div></div></div></div>`;
  }
  if (S.error) {
    return `<div class="card result"><div class="notice">${I('alert')}<div><b>Couldn't load that link</b><div class="muted small" style="margin-top:4px">${esc(S.error)}</div></div></div></div>`;
  }
  const a = S.analysis;
  if (!a) return featuresHTML();
  return a.type === 'playlist' ? playlistHTML(a) : videoHTML(a);
}

function featuresHTML() {
  const f = [
    ['video', 'Any quality', 'From 144p up to 4K/8K HDR, MP4, MKV or WEBM.'],
    ['music', 'Music', 'MP3, M4A, OPUS, FLAC or WAV with cover art & tags.'],
    ['captions', 'Subtitles', 'Every language, embedded or as SRT/VTT files.'],
    ['list', 'Playlists', 'Grab a whole playlist or channel in one click.'],
  ];
  return `<div class="features">${f.map(([ic, t, d]) => `<div class="feature"><div class="ic">${I(ic)}</div><div><b>${t}</b><span>${d}</span></div></div>`).join('')}</div>`;
}

async function analyze(raw, playlist = true) {
  const url = (raw || '').trim();
  if (!url) { toast('Paste a link first', 'err'); return; }
  S.input = url;
  S.analyzing = true; S.error = ''; S.analysis = null;
  rerenderResult(true);
  try {
    const data = isUrl(url) ? await api('/api/info', { body: { url, playlist } }) : await api('/api/search', { body: { q: url } });
    S.analysis = data;
    if (S.opts) rememberOpts();
    S.opts = defaultOpts();
    if (data.type === 'playlist') {
      S.plSel = new Set(data.search ? [] : data.entries.map((e) => e.index));
      S.plFilter = '';
    } else {
      pickDefaultQuality(data);
      const langs = new Set([...data.subtitles, ...data.auto_subtitles].map((l) => l.code));
      S.opts.subs.langs = S.opts.subs.langs.filter((l) => langs.has(l));
      if (!S.opts.subs.langs.length) {
        const pref = (S.settings.subtitle_langs || ['en'])[0];
        const m = data.subtitles.find((l) => l.code.startsWith(pref)) || data.auto_subtitles.find((l) => l.code === pref + '-orig' || l.code === pref);
        if (m) S.opts.subs.langs = [m.code];
      }
    }
  } catch (e) {
    S.error = e.message;
  }
  S.analyzing = false;
  rerenderResult(true);
}

function rerenderResult(scrollTo) {
  if (S.route !== 'download') return;
  const r = $('#result');
  if (!r) return;
  r.innerHTML = resultHTML();
  const btn = $('#url-form button[type=submit]');
  if (btn && !S.bulk) {
    btn.disabled = S.analyzing;
    btn.innerHTML = (S.analyzing ? '<span class="loader"></span>' : I('search')) + `<span>${S.analyzing ? 'Loading' : 'Go'}</span>`;
  }
  if (scrollTo && (S.analysis || S.error) && window.innerWidth < 900) r.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function pickDefaultQuality(a) {
  const want = String(S.opts.quality);
  if (!a.qualities.length) { S.opts.quality = 'best'; return; }
  if (want === 'best') return;
  const hs = a.qualities.map((q) => q.height);
  if (!hs.includes(+want)) {
    const lower = hs.filter((h) => h <= +want);
    S.opts.quality = String(lower.length ? lower[0] : hs[hs.length - 1]);
  }
}

function thumbHTML(src, dur, extra = '') {
  return `<div class="thumb"><div class="ph">${I('video', 'lg')}</div>${src ? `<img src="${esc(src)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">` : ''}
    ${dur ? `<span class="dur">${fmtDur(dur)}</span>` : ''}${extra}</div>`;
}

function videoHTML(a) {
  return `<div class="card result">
    <div class="media-head">
      ${thumbHTML(a.thumbnail, a.duration)}
      <div>
        <h2>${esc(a.title)}</h2>
        <div class="meta">
          ${a.uploader ? `<span>${I('user', 'sm')}${esc(a.uploader)}</span>` : ''}
          ${a.views ? `<span>${I('eye', 'sm')}${fmtViews(a.views)}</span>` : ''}
          ${a.upload_date ? `<span>${I('clock', 'sm')}${fmtDate(a.upload_date)}</span>` : ''}
          ${a.extractor && a.extractor !== 'Youtube' ? `<span>${I('globe', 'sm')}${esc(a.extractor)}</span>` : ''}
        </div>
        ${a.playlist_id ? `<button class="btn sm" style="margin-top:12px" data-act="load-playlist">${I('list', 'sm')} Load the whole playlist</button>` : ''}
        ${a.is_live ? `<div class="notice" style="margin-top:12px">${I('alert')}<div>This is a live stream. Downloading records it from now on.</div></div>` : ''}
      </div>
    </div>
    <div class="opts" id="opts">${optionsHTML(a)}</div>
  </div>`;
}

function playlistHTML(a) {
  const q = S.plFilter.toLowerCase();
  const list = a.entries.filter((e) => !q || (e.title || '').toLowerCase().includes(q));
  const allOn = a.entries.length && a.entries.every((e) => S.plSel.has(e.index));
  const hasVideoParam = /[?&]v=/.test(S.input);
  return `<div class="card result">
    <div class="media-head">
      ${thumbHTML(a.thumbnail, null, `<span class="dur">${I('list', 'sm')} ${a.count}</span>`)}
      <div>
        <div class="mode-tag">${a.bulk ? I('layers', 'sm') + ' Bulk' : a.search ? I('search', 'sm') + ' Search' : I('list', 'sm') + ' Playlist'}</div>
        <h2 style="margin-top:8px">${esc(a.title)}</h2>
        <div class="meta">${a.uploader ? `<span>${I('user', 'sm')}${esc(a.uploader)}</span>` : ''}<span>${a.count} ${a.search ? 'results' : 'videos'}</span></div>
        ${a.errors && a.errors.length ? `<div class="notice" style="margin-top:12px">${I('alert')}<div><b>${a.errors.length} line${a.errors.length > 1 ? 's' : ''} couldn't be loaded</b>
          <div class="small muted" style="margin-top:4px">${a.errors.slice(0, 6).map((x) => esc(x.line.slice(0, 80)) + ' — ' + esc(x.error.slice(0, 90))).join('<br>')}</div></div></div>` : ''}
        ${hasVideoParam && !a.search && !a.bulk ? `<button class="btn sm" style="margin-top:12px" data-act="only-video">${I('video', 'sm')} Just the video I linked</button>` : ''}
      </div>
    </div>
    <div class="pl-toolbar">
      <button class="btn sm" data-act="pl-all">${I(allOn ? 'x' : 'check', 'sm')} ${allOn ? 'Select none' : 'Select all'}</button>
      <div style="flex:1;min-width:180px;position:relative"><input class="input" id="pl-filter" placeholder="Filter…" value="${esc(S.plFilter)}" style="height:36px"></div>
      <span class="small muted"><b id="pl-count">${S.plSel.size}</b> selected</span>
    </div>
    <div class="pl-list" id="pl-list">
      ${list.map((e) => `<div class="pl-item ${S.plSel.has(e.index) ? 'on' : ''}" data-act="pl-toggle" data-i="${e.index}">
        <span class="check">${I('check')}</span>
        <span class="n">${e.index}</span>
        ${thumbHTML(e.thumbnail, null)}
        <div style="min-width:0"><div class="t">${esc(e.title)}</div><div class="tiny dim">${e.group ? I('list', 'sm') + ' ' + esc(e.group) + ' · ' : ''}${e.query ? '“' + esc(e.query) + '” · ' : ''}${esc(e.uploader || '')}</div></div>
        <span class="row"><span class="tiny dim d">${fmtDur(e.duration)}</span>
          <button class="btn icon sm ghost" data-act="pl-open" data-url="${esc(e.url)}" title="Choose exact quality">${I('settings', 'sm')}</button></span>
      </div>`).join('') || '<div class="empty small">Nothing matches.</div>'}
    </div>
    <div class="opts" id="opts">${optionsHTML(a)}</div>
  </div>`;
}

// ---- options panel (shared by single videos and playlists)
function optionsHTML(a) {
  const o = S.opts;
  const isPl = a.type === 'playlist';
  const modes = [['video', 'Video'], ['audio', 'Audio'], ['subtitles', 'Subtitles'], ['thumbnail', 'Thumbnail']];
  let body = '';
  if (o.mode === 'video') body = videoOpts(a, isPl);
  else if (o.mode === 'audio') body = audioOpts(a, isPl);
  else if (o.mode === 'subtitles') body = `<div class="section-title">Languages</div>${langPicker(a, isPl)}
      <div class="section-title">Format</div>${chips('subs.format', [['srt', 'SRT'], ['vtt', 'VTT'], ['ass', 'ASS'], ['best', 'Original']], o.subs.format)}
      <div class="include-list" style="margin-top:14px">${sw('subs.auto', 'Include auto-generated captions', 'Used when no hand-made subtitles exist', o.subs.auto)}</div>`;
  else body = `<div class="section-title">Image format</div>${chips('thumb_format', [['jpg', 'JPG'], ['png', 'PNG'], ['webp', 'WEBP']], o.thumb_format)}
      <p class="small muted">Saves the video's thumbnail in the highest resolution available.</p>`;
  return `<div class="seg" role="tablist">${modes.map(([m, l]) => `<button type="button" class="${o.mode === m ? 'on' : ''}" data-act="mode" data-v="${m}">${I(MODE_ICON[m], 'sm')}${l}</button>`).join('')}</div>
    <div style="margin-top:6px">${body}</div>
    <div class="section-title">Save to <span style="text-transform:none;letter-spacing:0;font-weight:500">— pick one or more</span></div>
    ${destChips(o)}
    <p class="tiny dim" style="margin:8px 0 0">${destText(o, isPl)}</p>
    <div class="dl-bar ${isPl ? 'sticky-dl' : ''}">
      <div class="sum"><b>${esc(summary(a))}</b>${esc(sizeHint(a))}</div>
      <button class="btn primary lg" data-act="download" ${isPl && !S.plSel.size ? 'disabled' : ''}>${I('download')} ${isPl ? `Download ${S.plSel.size}` : 'Download'}</button>
    </div>`;
}

function destChips(o) {
  const g = (S.status && S.status.gdrive) || {};
  const d = [['device', S.local ? 'monitor' : 'phone', 'This device'], ['library', 'grid', window.YouDownAndroid ? 'Library in the app' : 'Library on the PC'],
    ['drive', 'cloud', 'Google Drive' + (g.connected ? '' : ' (connect first)')]];
  return `<div class="chips">${d.map(([v, ic, label]) => `<button type="button" class="chip ${o.destinations.includes(v) ? 'on' : ''}" data-act="dest" data-v="${v}">
    <span class="check ${o.destinations.includes(v) ? 'on' : ''}" style="width:18px;height:18px;border-radius:6px">${I('check')}</span>${I(ic, 'sm')}${label}</button>`).join('')}</div>`;
}

function destText(o, isPl) {
  const t = [];
  if (o.destinations.includes('device')) t.push(AND ? (isPl ? 'saved to Download/YouDown as a folder' : 'saved to the phone\'s Download/YouDown folder') : isPl ? 'downloads to this device as a folder when everything is ready' : (S.local ? 'goes to your browser\'s Downloads folder' : 'goes straight to this device'));
  if (o.destinations.includes('library')) t.push('kept in the library on the PC');
  if (o.destinations.includes('drive')) t.push('uploaded to a public Google Drive folder (you get the link)');
  return t.length ? t.join(' · ').replace(/^./, (c) => c.toUpperCase()) + '.' : 'Pick at least one place.';
}

function chips(model, items, current, cls = '') {
  return `<div class="chips">${items.map(([v, label, sub, tag]) => `<button type="button" class="chip ${cls} ${String(current) === String(v) ? 'on' : ''}" data-act="set" data-k="${model}" data-v="${esc(v)}">
    ${label}${tag ? `<span class="tag">${tag}</span>` : ''}${sub ? `<span class="sub">${sub}</span>` : ''}</button>`).join('')}</div>`;
}

function sw(model, title, sub, on, disabled) {
  return `<label class="switch-row ${disabled ? 'dim' : ''}"><div class="txt"><b>${title}</b>${sub ? `<span>${sub}</span>` : ''}</div>
    <span class="switch"><input type="checkbox" data-model="${model}" ${on ? 'checked' : ''} ${disabled ? 'disabled' : ''}><span class="track"></span></span></label>`;
}

function videoOpts(a, isPl) {
  const o = S.opts;
  let qs;
  if (isPl) {
    qs = [['best', 'Best', 'highest available'], ...[2160, 1440, 1080, 720, 480, 360].map((h) => [String(h), h + 'p', resLabel(h) || 'or lower'])];
  } else {
    qs = [['best', 'Best', 'highest available'], ...a.qualities.map((q) => [String(q.height), `<span class="res">${q.height}p</span>`,
      [resLabel(q.height), q.size ? '~' + fmtBytes(q.size) : ''].filter(Boolean).join(' · ') || (q.fps ? q.fps + ' fps' : ''),
      [q.fps > 30 ? q.fps : '', q.hdr ? 'HDR' : ''].filter(Boolean).join(' ')])];
  }
  const sel = o.format_id ? '' : o.quality;
  const containerNote = o.container === 'webm' ? 'Thumbnail can\'t be embedded in WEBM.' : '';
  return `
    <div class="section-title">Quality</div>
    ${o.format_id ? `<div class="notice info" style="margin-bottom:10px">${I('info')}<div>Exact format <b class="mono">${esc(o.format_id)}</b> selected. <a href="#" data-act="clear-format">Use quality presets</a></div></div>` : ''}
    ${chips('quality', qs, sel, 'q')}
    <div class="opts-grid" style="margin-top:16px">
      <label class="field">Container<select class="input" data-model="container">
        ${[['mp4', 'MP4 — plays everywhere'], ['mkv', 'MKV — keeps everything'], ['webm', 'WEBM']].map(([v, l]) => `<option value="${v}" ${o.container === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <label class="field">Video codec<select class="input" data-model="codec">
        ${[['auto', 'Automatic (best quality)'], ['h264', 'H.264 — most compatible'], ['vp9', 'VP9'], ['av1', 'AV1 — smallest files']].map(([v, l]) => `<option value="${v}" ${o.codec === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
    </div>
    <div class="section-title">Include</div>
    <div class="include-list">
      ${sw('include_audio', 'Audio track', 'Turn off for a silent, video-only file', o.include_audio)}
      ${sw('subs_on', 'Subtitles', isPl ? 'Downloaded for every video when available' : (a.subtitles.length ? a.subtitles.length + ' languages + auto-generated' : (a.auto_subtitles.length ? 'Auto-generated captions available' : 'No subtitles for this video')), o.subs_on, !isPl && !a.subtitles.length && !a.auto_subtitles.length)}
      ${o.subs_on ? `<div class="sub-panel">${langPicker(a, isPl)}
        <div class="row wrap" style="margin-top:12px;gap:16px">
          ${miniCheck('subs.embed', 'Embed in video', o.subs.embed)}
          ${miniCheck('subs.save', 'Save as separate file', o.subs.save)}
          ${miniCheck('subs.auto', 'Allow auto-generated', o.subs.auto)}
        </div></div>` : ''}
      ${sw('thumb_embed', 'Thumbnail as cover', containerNote || 'Shows as the file\'s preview image', o.thumb_embed, o.container === 'webm')}
      ${sw('thumb_save', 'Save thumbnail image', 'Also keep the thumbnail as a .jpg file', o.thumb_save)}
      ${sw('metadata', 'Metadata & chapters', 'Title, artist, description, chapter marks', o.metadata)}
    </div>
    ${isPl ? '' : advancedFormats(a)}`;
}

function miniCheck(model, label, on) {
  return `<label class="row small" style="gap:8px;cursor:pointer"><span class="check ${on ? 'on' : ''}">${I('check')}</span>${label}
    <input type="checkbox" data-model="${model}" ${on ? 'checked' : ''} style="display:none"></label>`;
}

function audioOpts(a, isPl) {
  const o = S.opts;
  const lossless = ['flac', 'wav'].includes(o.audio_format);
  const best = a.best_audio;
  return `
    <div class="section-title">Format</div>
    ${chips('audio_format', [['mp3', 'MP3', 'universal'], ['m4a', 'M4A', 'AAC'], ['opus', 'OPUS', 'efficient'], ['flac', 'FLAC', 'lossless'], ['wav', 'WAV', 'uncompressed'], ['best', 'Original', 'no conversion']], o.audio_format)}
    ${lossless || o.audio_format === 'best' ? '' : `<div class="section-title">Quality</div>
      ${chips('audio_quality', [['320', '320 kbps', 'best'], ['256', '256 kbps'], ['192', '192 kbps'], ['128', '128 kbps', 'small'], ['best', 'VBR', 'auto']], o.audio_quality)}`}
    ${!isPl && best ? `<p class="small muted" style="margin:10px 0 0">Source audio: ${esc(best.acodec || '')} ${best.abr ? Math.round(best.abr) + ' kbps' : ''}${best.size ? ' · ' + fmtBytes(best.size) : ''}</p>` : ''}
    <div class="section-title">Include</div>
    <div class="include-list">
      ${sw('thumb_embed', 'Cover art', 'Embed the thumbnail as album art', o.thumb_embed, o.audio_format === 'wav')}
      ${sw('thumb_save', 'Save cover image', 'Also keep the artwork as a .jpg file', o.thumb_save)}
      ${sw('metadata', 'Tags & chapters', 'Title, artist, album, chapters', o.metadata)}
      ${sw('subs_on', 'Lyrics / subtitles file', 'Save subtitles next to the song when available', o.subs_on)}
      ${o.subs_on ? `<div class="sub-panel">${langPicker(a, isPl)}</div>` : ''}
    </div>`;
}

function langPicker(a, isPl) {
  const o = S.opts;
  if (isPl || !a.subtitles) {
    return `<div class="small muted" style="margin-bottom:8px">Pick languages (used when the video has them)</div>
      ${chipsMulti(COMMON_LANGS.map(([c, n]) => ({ code: c, name: n })), o.subs.langs)}`;
  }
  const f = S.langFilter.toLowerCase();
  const manual = a.subtitles;
  const auto = a.auto_subtitles.filter((l) => !f || l.name.toLowerCase().includes(f) || l.code.toLowerCase().includes(f));
  if (!manual.length && !a.auto_subtitles.length) return '<div class="small muted">This video has no subtitles.</div>';
  return `${manual.length ? `<div class="small muted" style="margin-bottom:8px">Subtitles</div>${chipsMulti(manual, o.subs.langs)}` : ''}
    ${a.auto_subtitles.length ? `<div class="row" style="margin:12px 0 8px"><span class="small muted" style="flex:1">Auto-generated & translated</span>
      <input class="input" id="lang-filter" placeholder="Search language" value="${esc(S.langFilter)}" style="height:32px;max-width:180px;font-size:13px"></div>
      <div class="lang-list">${chipsMulti(auto.slice(0, 200), o.subs.langs, true)}</div>` : ''}`;
}

function chipsMulti(list, sel, isAuto) {
  return `<div class="chips">${list.map((l) => `<button type="button" class="chip small ${sel.includes(l.code) ? 'on' : ''}" data-act="lang" data-v="${esc(l.code)}">
    ${esc(l.name)}${isAuto && l.code.endsWith('-orig') ? '<span class="tag">ORIGINAL</span>' : ''}</button>`).join('')}</div>`;
}

function advancedFormats(a) {
  const o = S.opts;
  const rows = a.formats.filter((f) => f.video || f.audio).slice().reverse();
  return `<details class="adv"><summary>${I('chevron', 'sm')} All formats (${rows.length}) — pick an exact one</summary>
    <div class="fmt-wrap"><table class="fmt-table"><thead><tr><th>ID</th><th>Type</th><th>Resolution</th><th>Codec</th><th>Bitrate</th><th>Size</th></tr></thead><tbody>
    ${rows.map((f) => `<tr class="${o.format_id === f.id ? 'on' : ''}" data-act="pick-format" data-v="${esc(f.id)}" data-audio="${f.audio ? 1 : 0}" data-video="${f.video ? 1 : 0}">
      <td class="mono">${esc(f.id)}</td><td>${f.video && f.audio ? 'video+audio' : f.video ? 'video' : 'audio'} <span class="dim">${esc(f.ext)}</span></td>
      <td>${f.height ? f.height + 'p' + (f.fps > 30 ? f.fps : '') : '—'} ${f.dynamic_range && f.dynamic_range !== 'SDR' ? 'HDR' : ''}</td>
      <td class="dim">${esc([f.vcodec, f.acodec].filter(Boolean).join(' / '))}</td>
      <td class="dim">${f.tbr ? Math.round(f.tbr) + 'k' : ''}</td><td class="dim">${f.size ? fmtBytes(f.size) : ''}</td></tr>`).join('')}
    </tbody></table></div></details>`;
}

function summary(a) {
  const o = S.opts;
  if (o.mode === 'video') {
    const q = o.format_id ? 'Format ' + o.format_id : (o.quality === 'best' ? 'Best quality' : o.quality + 'p');
    const parts = [o.include_audio ? 'video + audio' : 'video only'];
    if (o.subs_on && o.subs.langs.length) parts.push('subtitles (' + o.subs.langs.slice(0, 3).join(', ') + (o.subs.langs.length > 3 ? '…' : '') + ')');
    if (o.thumb_embed && o.container !== 'webm') parts.push('cover');
    if (o.thumb_save) parts.push('thumbnail file');
    return `${q} ${o.container.toUpperCase()} · ${parts.join(' + ')}`;
  }
  if (o.mode === 'audio') {
    const f = o.audio_format === 'best' ? 'Original audio' : o.audio_format.toUpperCase();
    const q = ['flac', 'wav', 'best'].includes(o.audio_format) ? '' : (o.audio_quality === 'best' ? ' VBR' : ' ' + o.audio_quality + ' kbps');
    return f + q + (o.thumb_embed ? ' · cover art' : '');
  }
  if (o.mode === 'subtitles') return o.subs.langs.length ? `Subtitles: ${o.subs.langs.join(', ')} (${o.subs.format.toUpperCase()})` : 'Choose at least one language';
  return 'Thumbnail · ' + o.thumb_format.toUpperCase();
}

function sizeHint(a) {
  if (a.type === 'playlist') return S.plSel.size + ' of ' + a.count + ' items';
  if (S.opts.mode === 'video' && !S.opts.format_id) {
    const q = S.opts.quality === 'best' ? a.qualities[0] : a.qualities.find((x) => String(x.height) === String(S.opts.quality));
    if (q && q.size) return 'About ' + fmtBytes(q.size);
  }
  return a.duration ? 'Length ' + fmtDur(a.duration) : '';
}

function rerenderOpts() {
  rememberOpts();
  const el = $('#opts');
  if (el && S.analysis) el.innerHTML = optionsHTML(S.analysis);
}

function setPath(obj, path, val) {
  const ks = path.split('.');
  let o = obj;
  ks.slice(0, -1).forEach((k) => { o = o[k]; });
  o[ks[ks.length - 1]] = val;
}

async function startDownload() {
  const a = S.analysis;
  const o = S.opts;
  if (!a) return;
  const wantSubs = o.mode === 'subtitles' || o.subs_on;
  if (o.mode === 'subtitles' && !o.subs.langs.length) { toast('Pick at least one subtitle language', 'err'); return; }
  const options = {
    mode: o.mode,
    quality: o.quality,
    format_id: o.format_id,
    format_has_audio: o.format_has_audio,
    container: o.container,
    codec: o.codec,
    include_audio: o.include_audio,
    audio_format: o.audio_format,
    audio_quality: o.audio_quality,
    subtitles: wantSubs && o.subs.langs.length ? {
      langs: o.subs.langs, auto: o.subs.auto, format: o.subs.format,
      embed: o.mode === 'video' && o.subs.embed, save: o.mode !== 'video' || o.subs.save || !o.subs.embed,
    } : null,
    thumbnail_opts: { embed: o.thumb_embed, save: o.thumb_save || o.mode === 'thumbnail', format: o.thumb_format },
    metadata: o.metadata,
    destinations: o.destinations,
  };
  if (!o.destinations.length) { toast('Pick where to save (This device, Library or Google Drive)', 'err'); return; }
  let items, playlistTitle = '';
  if (a.type === 'playlist') {
    items = a.entries.filter((e) => S.plSel.has(e.index)).map((e) => (a.bulk
      ? { url: e.url, title: e.title, thumbnail: e.thumbnail, playlist_title: e.group || null, playlist_index: e.group ? e.pl_index : null }
      : { url: e.url, title: e.title, thumbnail: e.thumbnail, playlist_index: a.search ? null : e.index }));
    if (!a.search && !a.bulk) playlistTitle = a.title;
  } else {
    items = [{ url: a.url || S.input, title: a.title, thumbnail: a.thumbnail }];
  }
  if (!items.length) return;
  try {
    const res = await api('/api/download', { body: { items, options, playlist_title: playlistTitle, device_id: S.deviceId } });
    res.jobs.forEach((j) => S.jobs.set(j.id, j));
    updateBadges();
    if (res.batch) S.batches.set(res.batch.id, res.batch);
    toast(`<b>${items.length > 1 ? items.length + ' downloads' : 'Download'} started</b>${o.destinations.includes('device') ? '<div class="small muted">Saves to this device when ready — keep this page open</div>' : ''}`, 'ok', {
      icon: 'download', action: 'View queue', onAction: () => { location.hash = '#/queue'; },
    });
  } catch (e) { toast(e.message, 'err'); }
}

// ------------------------------------------------------------------ queue page
function pageQueue() {
  const jobs = Array.from(S.jobs.values()).sort((a, b) => b.created - a.created);
  const active = jobs.filter((j) => ['queued', 'running', 'processing'].includes(j.status));
  const done = jobs.filter((j) => !['queued', 'running', 'processing'].includes(j.status));
  return `<div class="page-head"><div><h1>Queue</h1><p>${active.length ? `${active.length} active download${active.length > 1 ? 's' : ''}` : 'Nothing downloading right now'}</p></div>
    <span class="spacer"></span>
    ${active.length ? `<button class="btn sm" data-act="cancel-all">${I('x', 'sm')} Cancel all</button>` : ''}
    ${done.length ? `<button class="btn sm" data-act="clear-done">${I('trash', 'sm')} Clear finished</button>` : ''}</div>
    ${jobs.length ? `
      ${Array.from(S.batches.values()).filter((b) => b.total > 1 || (b.drive && (b.drive.link || b.drive.error))).length ? `<div class="section-title">Folders</div>
        ${Array.from(S.batches.values()).filter((b) => b.total > 1 || (b.drive && (b.drive.link || b.drive.error))).sort((a, b) => b.created - a.created).map(batchCard).join('')}
        <div style="height:16px"></div>` : ''}
      ${active.length ? `<div class="section-title">Active</div>${active.map(jobCard).join('')}` : ''}
      ${done.length ? `<div class="section-title" style="margin-top:26px">Finished</div>${done.map(jobCard).join('')}` : ''}`
    : emptyState('layers', 'Your queue is empty', 'Paste a link on the Download page to get started.', '<a class="btn primary" href="#/download">' + I('download') + ' Download something</a>')}`;
}

function jobCard(j) {
  const st = j.status;
  const pct = st === 'done' ? 100 : (j.progress || 0);
  const indet = (st === 'running' && !j.progress && !j.total) || st === 'processing' || (st === 'running' && j.stage && j.stage.startsWith('Installing'));
  const info = [];
  if (st === 'running' && j.total) info.push(`${fmtBytes(j.downloaded)} / ${fmtBytes(j.total)}`);
  if (st === 'running' && j.speed) info.push(fmtBytes(j.speed) + '/s');
  if (st === 'running' && j.eta != null) info.push(fmtEta(j.eta));
  if (st === 'running' && j.parts > 1) info.push(`part ${j.part}/${j.parts}`);
  const where = [];
  if (j.outputs && j.outputs.length) where.push(j.device_id === S.deviceId ? 'ready for this device' : 'ready for another device');
  if (j.library_id) where.push('in your library');
  if (j.drive && j.drive.status === 'done') where.push('on Google Drive');
  const stageTxt = st === 'queued' ? 'Waiting…' : st === 'done' ? `<span class="status-done">✓ ${where.length ? where.join(' · ').replace(/^./, (c) => c.toUpperCase()) : 'Done'}</span>`
    : st === 'error' ? '<span class="status-error">Failed</span>' : st === 'cancelled' ? 'Cancelled' : esc(j.stage || 'Starting');
  return `<div class="job" id="job-${j.id}">
    ${thumbHTML(j.thumbnail, null)}
    <div style="min-width:0">
      <div class="row" style="gap:8px"><span class="mode-tag">${I(MODE_ICON[j.mode] || 'download', 'sm')}${esc(j.mode)}</span><div class="title">${esc(j.title)}</div></div>
      <div class="stage"><span>${stageTxt}</span>${info.map((x) => `<span>${x}</span>`).join('')}${j.playlist ? `<span class="dim">${I('list', 'sm')} ${esc(j.playlist)}</span>` : ''}</div>
      ${['done', 'error', 'cancelled'].includes(st) ? '' : `<div class="progress ${indet ? 'indet' : ''} ${st === 'queued' ? 'idle' : ''}"><i style="width:${pct}%"></i></div>`}
      ${st === 'error' ? `<div class="err">${esc(j.error)}</div>` : ''}
      ${(j.warnings || []).map((w) => `<div class="err" style="color:var(--warn)">⚠ ${esc(w)}</div>`).join('')}
      ${j.drive && j.drive.status === 'done' && j.drive.folder ? `<div class="tiny" style="margin-top:4px">${I('cloud', 'sm')} <a href="${esc(j.drive.folder)}" target="_blank" rel="noopener">In Google Drive</a></div>` : ''}
    </div>
    <div class="acts row" style="gap:6px">
      ${st === 'running' || st === 'processing' || st === 'queued' ? `<span class="small mono" style="min-width:46px;text-align:right">${indet ? '' : Math.floor(pct) + '%'}</span><button class="btn icon sm" data-act="job-cancel" data-id="${j.id}" title="Cancel">${I('x', 'sm')}</button>` : ''}
      ${st === 'done' && j.library_id ? `<button class="btn sm primary" data-act="open-item" data-id="${j.library_id}">${I('play', 'sm')} Open</button>` : ''}
      ${st === 'done' && j.outputs && j.outputs.length ? `
        ${j.outputs.map((o) => `<a class="btn sm ${o.index === 0 ? 'primary' : ''}" href="/api/jobs/${j.id}/file/${o.index}" download title="${esc(o.name)}">${I(o.index === 0 ? 'download' : KIND_ICON[o.kind] || 'download', 'sm')} ${o.index === 0 ? 'Save' : esc(o.name.split('.').pop().toUpperCase())}</a>`).join('')}
        ${j.library_id ? '' : `<button class="btn sm" data-act="job-keep" data-id="${j.id}" title="Also keep it in the library on the PC">${I('grid', 'sm')} Keep</button>`}` : ''}
      ${st === 'error' || st === 'cancelled' ? `<button class="btn sm" data-act="job-retry" data-id="${j.id}">${I('refresh', 'sm')} Retry</button>` : ''}
      ${['done', 'error', 'cancelled'].includes(st) ? `<button class="btn icon sm ghost" data-act="job-remove" data-id="${j.id}" title="Remove from list">${I('x', 'sm')}</button>` : ''}
    </div></div>`;
}

function emptyState(ic, title, text, action = '') {
  return `<div class="empty"><div class="ic">${I(ic)}</div><h3>${title}</h3><p>${text}</p>${action}</div>`;
}

// ------------------------------------------------------------------ library page
function pageLibrary() {
  const counts = { all: S.library.length, video: 0, audio: 0, subtitle: 0, image: 0 };
  S.library.forEach((i) => { counts[i.kind] = (counts[i.kind] || 0) + 1; });
  const filters = [['all', 'All'], ['video', 'Videos'], ['audio', 'Music'], ['subtitle', 'Subtitles'], ['image', 'Images']].filter(([k]) => k === 'all' || counts[k]);
  return `<div class="page-head"><div><h1>Library</h1><p>${S.library.length} item${S.library.length === 1 ? '' : 's'} downloaded${isPC() ? ` · <a href="#" data-act="open-folder">open folder</a>` : ''}</p></div></div>
    <div class="lib-toolbar">
      <div class="seg">${filters.map(([k, l]) => `<button class="${S.libFilter === k ? 'on' : ''}" data-act="lib-filter" data-v="${k}">${l} <span class="dim tiny">${counts[k] || 0}</span></button>`).join('')}</div>
      <div class="search">${I('search', 'sm')}<input class="input" id="lib-q" placeholder="Search your downloads" value="${esc(S.libQuery)}"></div>
    </div>
    <div id="lib-grid">${libraryGrid()}</div>`;
}

function libraryGrid() {
  const q = S.libQuery.toLowerCase();
  const items = S.library.filter((i) => (S.libFilter === 'all' || i.kind === S.libFilter) &&
    (!q || i.title.toLowerCase().includes(q) || (i.uploader || '').toLowerCase().includes(q) || (i.playlist || '').toLowerCase().includes(q)));
  if (!S.library.length) return emptyState('grid', 'No downloads yet', 'Everything you download shows up here, ready to play, share or send to your phone.', '<a class="btn primary" href="#/download">' + I('download') + ' Start downloading</a>');
  if (!items.length) return emptyState('search', 'No matches', 'Try another search or filter.');
  return `<div class="grid">${items.map(tile).join('')}</div>`;
}

function renderLibraryGrid() { const g = $('#lib-grid'); if (g) g.innerHTML = libraryGrid(); else renderPage(true); }

function thumbImg(it) {
  if (it.kind === 'audio' && !it.thumb) return `<div class="audio-art">${I('music')}</div>`;
  return it.thumb ? `<img src="${esc(it.thumb)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : `<div class="ph">${I(KIND_ICON[it.kind] || 'inbox', 'lg')}</div>`;
}

function tile(it) {
  return `<div class="tile" data-act="open-item" data-id="${it.id}">
    <div class="thumb">${thumbImg(it)}
      <span class="kind-badge">${I(KIND_ICON[it.kind] || 'inbox')}${esc(it.file.name.split('.').pop().toUpperCase())}</span>
      ${it.duration ? `<span class="dur">${fmtDur(it.duration)}</span>` : ''}
      ${['video', 'audio'].includes(it.kind) ? `<div class="play-ov"><span>${I('play')}</span></div>` : ''}
    </div>
    <div class="body"><div class="t">${esc(it.title)}</div>
      <div class="m"><span>${fmtBytes(it.file.size)}</span><span>·</span><span>${timeAgo(it.created)}</span>
      ${it.gdrive ? `<span title="On Google Drive">${I('cloud', 'sm')}</span>` : ''}${it.extras.length ? `<span title="Extra files">+${it.extras.length}</span>` : ''}</div>
    </div></div>`;
}

function fileUrl(it, download, extra) {
  let u = `/api/library/${it.id}/file`;
  const p = [];
  if (download) p.push('download=1');
  if (extra != null && extra >= 0) p.push('extra=' + extra);
  return u + (p.length ? '?' + p.join('&') : '');
}

function openItem(id, fallback) {
  const it = S.library.find((i) => i.id === id) || fallback;
  if (!it) { toast('File not found', 'err'); return; }
  const subs = it.extras.filter((e) => e.kind === 'subtitle' && /\.(srt|vtt)$/i.test(e.name));
  let player = '';
  if (it.kind === 'video') {
    player = `<video class="player" controls autoplay playsinline preload="metadata" src="${fileUrl(it)}" ${it.thumb ? `poster="${esc(it.thumb)}"` : ''}>
      ${subs.map((s, n) => `<track kind="subtitles" src="/api/library/${it.id}/subtitle.vtt?extra=${s.index}" label="${esc(s.name.split('.').slice(-2, -1)[0] || 'Subtitles')}" ${n === 0 ? '' : ''}>`).join('')}</video>
      ${/\.(mkv)$/i.test(it.file.name) ? '<p class="tiny dim" style="margin:8px 0 0">MKV files may not play in every browser — use "Save to this device" to watch in your video app.</p>' : ''}`;
  } else if (it.kind === 'audio') {
    player = `<div class="audio-player">${it.thumb ? `<img src="${esc(it.thumb)}" alt="">` : `<div class="logo-mark" style="width:96px;height:96px;background:rgba(255,255,255,.2)">${I('music', 'lg')}</div>`}
      <div style="flex:1;min-width:0"><b style="display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(it.title)}</b><span class="small" style="opacity:.85">${esc(it.uploader || '')}</span>
      <audio controls autoplay src="${fileUrl(it)}"></audio></div></div>`;
  } else if (it.kind === 'image') {
    player = `<img src="${fileUrl(it)}" alt="" style="width:100%;border-radius:14px">`;
  } else {
    player = `<div class="notice info">${I('captions')}<div><b>${esc(it.file.name)}</b><div class="small muted">${fmtBytes(it.file.size)}</div></div></div>`;
  }
  const canShare = !!navigator.share || !!AND;
  const others = S.devices.filter((d) => d.online && d.id !== S.deviceId);
  const m = modal(`<div class="modal-head"><h3>${esc(it.title)}</h3><button class="btn icon ghost" data-close>${I('x')}</button></div>
    <div class="modal-body">
      ${player}
      <div class="row wrap small muted" style="margin-top:12px;gap:14px">
        <span>${I(KIND_ICON[it.kind], 'sm')} ${esc(it.file.name)}</span><span>${fmtBytes(it.file.size)}</span>
        ${it.playlist ? `<span>${I('list', 'sm')} ${esc(it.playlist)}</span>` : ''}
      </div>
      <div class="action-grid">
        <a class="btn primary" href="${fileUrl(it, true)}" download>${I('download')}Save to this device</a>
        ${canShare ? `<button class="btn" data-a="share">${I('share')}Share</button>` : ''}
        <button class="btn" data-a="send">${I('send')}Send to device${others.length ? ` <span class="badge">${others.length}</span>` : ''}</button>
        <button class="btn" data-a="drive">${I('cloud')}${it.gdrive ? 'Upload again' : 'Google Drive'}</button>
        ${it.gdrive ? `<a class="btn" href="${esc(it.gdrive)}" target="_blank" rel="noopener">${I('external')}Open in Drive</a>` : ''}
        ${isPC() ? `<button class="btn" data-a="reveal">${I('folder')}Show in folder</button>` : ''}
        ${it.url ? `<a class="btn" href="${esc(it.url)}" target="_blank" rel="noopener">${I('external')}Original page</a>` : ''}
        <button class="btn danger" data-a="delete">${I('trash')}Delete</button>
      </div>
      ${it.extras.length ? `<div class="section-title" style="margin-top:22px">Extra files</div>
        ${it.extras.map((e) => `<div class="extra-row">${I(KIND_ICON[e.kind] || 'inbox', 'sm')}<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(e.name)}</span>
          <span class="dim tiny">${fmtBytes(e.size)}</span>
          <button class="btn icon sm ghost" data-a="drive-extra" data-x="${e.index}" title="Upload to Google Drive">${I('cloud', 'sm')}</button>
          <a class="btn icon sm" href="${fileUrl(it, true, e.index)}" download title="Download">${I('download', 'sm')}</a></div>`).join('')}` : ''}
    </div>`);
  m.el.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-a]');
    if (!b) return;
    const a = b.dataset.a;
    if (a === 'share') shareItem(it, b);
    else if (a === 'send') pickDevice(it);
    else if (a === 'drive') uploadDrive(it.id, -1);
    else if (a === 'drive-extra') uploadDrive(it.id, +b.dataset.x);
    else if (a === 'reveal') api(`/api/library/${it.id}/reveal`, { method: 'POST' }).catch((err) => toast(err.message, 'err'));
    else if (a === 'delete') {
      if (await confirmBox('Delete this download?', `"${it.title}" and its extra files will be removed from your PC.`, 'Delete', true)) {
        try { await api(`/api/library/${it.id}`, { method: 'DELETE' }); m.close(); toast('Deleted', 'ok', { icon: 'trash' }); } catch (err) { toast(err.message, 'err'); }
      }
    }
  });
}

async function shareItem(it, btn) {
  const url = location.origin + fileUrl(it, true);
  if (AND) { AND.share(absUrl(fileUrl(it)), it.file.name, it.file.mime || ''); return; }
  try {
    if (navigator.canShare && it.file.size < 300 * 1024 * 1024) {
      btn.innerHTML = '<span class="loader"></span>Preparing…';
      const blob = await (await fetch(fileUrl(it))).blob();
      const file = new File([blob], it.file.name, { type: it.file.mime || blob.type });
      btn.innerHTML = I('share') + 'Share';
      if (navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], title: it.title });
        return;
      }
    }
    await navigator.share({ title: it.title, url });
  } catch (e) {
    btn.innerHTML = I('share') + 'Share';
    if (e.name !== 'AbortError') copyText(url);
  }
}

function pickDevice(it) {
  const others = S.devices.filter((d) => d.id !== S.deviceId);
  const m = modal(`<div class="modal-head"><h3>Send to a device</h3><button class="btn icon ghost" data-close>${I('x')}</button></div>
    <div class="modal-body">
      ${others.length ? others.map((d) => `<div class="device"><div class="ic">${I(/PC|Mac|Linux|Chromebook/.test(d.kind) ? 'monitor' : 'phone')}<span class="dot ${d.online ? 'ok' : ''}"></span></div>
        <div style="flex:1;min-width:0"><b>${esc(d.name)}</b><div class="tiny dim">${d.online ? 'Online' : 'Offline · last seen ' + timeAgo(d.last_seen)}</div></div>
        <button class="btn sm ${d.online ? 'primary' : ''}" data-send="${d.id}" ${d.online ? '' : 'disabled'}>${I('send', 'sm')} Send</button></div>`).join('')
      : `<div class="empty" style="padding:20px">${I('phone', 'lg')}<p>No other devices yet.<br>Open YouDown on your phone (see <a href="#/devices" data-close>Devices</a>) and it will show up here.</p></div>`}
    </div>`, { narrow: true });
  m.el.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-send]');
    if (!b) return;
    try {
      await api(`/api/devices/${b.dataset.send}/send`, { body: { item_id: it.id, from: S.deviceName } });
      toast('Sent! It will pop up on the other device.', 'ok', { icon: 'send' });
      m.close();
    } catch (err) { toast(err.message, 'err'); }
  });
}

async function uploadDrive(id, extra) {
  const g = S.status.gdrive || {};
  if (!g.connected) {
    toast('Connect Google Drive in Settings first', 'err', { action: 'Settings', onAction: () => { $$('.modal-back').forEach((x) => x.remove()); location.hash = '#/settings'; setTimeout(() => $('#gdrive-card')?.scrollIntoView({ behavior: 'smooth' }), 100); } });
    return;
  }
  try {
    await api('/api/gdrive/upload', { body: { item_id: id, extra } });
  } catch (e) { toast(e.message, 'err'); }
}

// ------------------------------------------------------------------ devices page
function qrImg(data) { return `<div class="qr"><img src="/api/qr?data=${encodeURIComponent(data)}" alt="QR code"></div>`; }

function pageDevices() {
  const st = S.status;
  const t = st.tunnel || {};
  const lan = st.lan_urls[0];
  const pin = S.local ? st.pin : null;
  return `<div class="page-head"><div><h1>Devices</h1><p>Use YouDown from your phone, tablet or any other computer.</p></div></div>
    <div class="two-col">
      <div class="card">
        <div class="row"><div class="feature" style="padding:0;border:0;background:none"><div class="ic" style="margin:0">${I('wifi')}</div></div>
          <div><h2>Same Wi-Fi</h2><div class="small muted">Phones and PCs on your home network</div></div></div>
        ${lan ? `<div class="qr-box">${qrImg(lan)}
          <div class="stack" style="flex:1;min-width:0;gap:10px">
            <div class="small muted">Scan with your phone camera or open:</div>
            ${st.lan_urls.map((u) => `<div class="addr"><span>${esc(u)}</span><button class="btn icon sm ghost" data-act="copy" data-v="${esc(u)}">${I('copy', 'sm')}</button></div>`).join('')}
            ${pin ? `<div><div class="tiny dim">PIN for other devices</div><div class="pin-show">${esc(pin)}</div></div>` : ''}
          </div></div>` : `<div class="notice" style="margin-top:14px">${I('alert')}<div>No network connection found.</div></div>`}
      </div>
      <div class="card">
        <div class="row"><div class="feature" style="padding:0;border:0;background:none"><div class="ic" style="margin:0">${I('globe')}</div></div>
          <div style="flex:1"><h2>From anywhere</h2><div class="small muted">Mobile data, work, a friend's house…</div></div>
          ${isPC() ? `<label class="switch"><input type="checkbox" data-act="tunnel" ${t.status === 'on' || t.status === 'starting' ? 'checked' : ''}><span class="track"></span></label>` : ''}</div>
        ${t.status === 'on' ? `<div class="qr-box">${qrImg(t.url)}
            <div class="stack" style="flex:1;min-width:0;gap:10px">
              <div class="small muted">Your private internet address${t.provider ? ` (via ${esc(t.provider)})` : ''}:</div>
              <div class="addr"><span>${esc(t.url)}</span><button class="btn icon sm ghost" data-act="copy" data-v="${esc(t.url)}">${I('copy', 'sm')}</button></div>
              ${pin ? `<div><div class="tiny dim">PIN</div><div class="pin-show">${esc(pin)}</div></div>` : ''}
              ${t.note ? `<div class="tiny" style="color:var(--warn)">${esc(t.note)}</div>` : ''}
              <div class="tiny dim">Secure HTTPS · always protected by your PIN · new address each time it starts.
                Won't open? Turn off "Private DNS" / ad-blocking DNS on the phone, or try mobile data.</div>
            </div></div>`
        : t.status === 'starting' ? `<div class="row" style="margin-top:18px"><span class="loader"></span><span class="muted">${esc(t.note || 'Connecting to the internet…')}</span></div>
            <p class="tiny dim">The address appears once it really works — this can take up to a minute.</p>`
        : t.status === 'error' ? `<div class="notice" style="margin-top:14px">${I('alert')}<div>${esc(t.error)}</div></div>`
        : `<p class="muted small" style="margin-top:14px">Turn this on to get a secure web address that works from any network — no router setup needed. Your PIN is always required.</p>
           ${isPC() ? '' : `<p class="small dim">${AND ? 'Not available in the phone app — the phone already downloads by itself. Use the PC version for access from anywhere.' : 'Only the PC running YouDown can turn this on.'}</p>`}`}
      </div>
    </div>
    <div class="card" style="margin-top:16px">
      <h2>This device</h2>
      <div class="row" style="margin-top:12px">
        <input class="input" id="dev-name" value="${esc(S.deviceName)}" maxlength="40" placeholder="Device name" style="max-width:320px">
        <button class="btn" data-act="dev-rename">${I('check', 'sm')} Save</button>
      </div>
      <p class="small muted" style="margin-bottom:0">Other devices see this name when sending you files.</p>
    </div>
    <div class="card" style="margin-top:16px">
      <div class="row"><h2 style="flex:1">Connected devices</h2><span class="small muted" id="dev-count"></span></div>
      <div id="dev-list">${deviceListHTML()}</div>
    </div>
    <div class="card" style="margin-top:16px">
      <h2>Install on your phone</h2>
      <ol class="steps">
        <li>Open the address above on your phone and enter the PIN.</li>
        <li><b>iPhone:</b> tap Share → <i>Add to Home Screen</i>. <b>Android:</b> tap ⋮ → <i>Install app</i> / <i>Add to Home screen</i>.</li>
        <li>With the internet address (HTTPS) on Android, you can share links straight from the YouTube app to YouDown.</li>
      </ol>
    </div>`;
}

function deviceListHTML() {
  if (!S.devices.length) return '<p class="muted small">No devices yet.</p>';
  return S.devices.map((d) => `<div class="device">
    <div class="ic">${I(/PC|Mac|Linux|Chromebook/.test(d.kind) ? 'monitor' : 'phone')}<span class="dot ${d.online ? 'ok' : ''}"></span></div>
    <div style="flex:1;min-width:0"><b>${esc(d.name)}</b>${d.id === S.deviceId ? ' <span class="mode-tag">You</span>' : ''}
      <div class="tiny dim">${esc(d.kind)} · ${esc(d.ip)} · ${d.online ? 'online' : 'last seen ' + timeAgo(d.last_seen)}</div></div>
    ${d.id !== S.deviceId && d.online ? `<button class="btn sm" data-act="send-pick" data-id="${d.id}">${I('send', 'sm')} Send a file</button>` : ''}
  </div>`).join('');
}

function renderDeviceList() { const l = $('#dev-list'); if (l) l.innerHTML = deviceListHTML(); }

function sendPicker(deviceId) {
  const items = S.library.slice(0, 60);
  const m = modal(`<div class="modal-head"><h3>Choose a file to send</h3><button class="btn icon ghost" data-close>${I('x')}</button></div>
    <div class="modal-body">${items.length ? items.map((it) => `<div class="device" style="cursor:pointer" data-pick="${it.id}">
      <div class="thumb" style="width:80px;flex:none">${thumbImg(it)}</div>
      <div style="flex:1;min-width:0"><b style="display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(it.title)}</b><span class="tiny dim">${esc(it.file.name.split('.').pop().toUpperCase())} · ${fmtBytes(it.file.size)}</span></div>
      ${I('send', 'sm')}</div>`).join('') : '<p class="muted">Your library is empty.</p>'}</div>`);
  m.el.addEventListener('click', async (e) => {
    const p = e.target.closest('[data-pick]');
    if (!p) return;
    try {
      await api(`/api/devices/${deviceId}/send`, { body: { item_id: p.dataset.pick, from: S.deviceName } });
      toast('Sent!', 'ok', { icon: 'send' });
      m.close();
    } catch (err) { toast(err.message, 'err'); }
  });
}

// ------------------------------------------------------------------ settings page
function pageSettings() {
  const s = S.settings;
  const st = S.status;
  const libs = st.libs || {};
  const inst = libs.installed || {};
  const latest = libs.latest || {};
  const au = st.app_update || {};
  const g = st.gdrive || {};
  const L = !S.local;
  const tools = st.tools || {};
  const sel = (k, opts) => `<select class="input" data-setting="${k}">${opts.map(([v, l]) => `<option value="${v}" ${String(s[k]) === String(v) ? 'selected' : ''}>${l}</option>`).join('')}</select>`;
  const ssw = (k, title, sub, disabled) => `<label class="switch-row ${disabled ? 'dim' : ''}"><div class="txt"><b>${title}</b>${sub ? `<span>${sub}</span>` : ''}</div>
    <span class="switch"><input type="checkbox" data-setting="${k}" ${s[k] ? 'checked' : ''} ${disabled ? 'disabled' : ''}><span class="track"></span></span></label>`;
  return `<div class="page-head"><div><h1>Settings</h1><p>Changes are saved automatically.</p></div></div>
  <div class="set-layout">
    <div class="card">
      <h2>Downloads</h2>
      <div class="field-grid" style="margin-top:14px">
        <label class="field" style="grid-column:1/-1">Save files to
          <div class="row"><input class="input" data-setting="download_dir" value="${esc(s.download_dir)}" ${L ? 'disabled' : ''}>
          ${isPC() ? `<button class="btn" data-act="open-folder" title="Open folder">${I('folder', 'sm')}</button>` : ''}</div></label>
        <label class="field">Downloads at the same time${sel('concurrent', [[1, '1'], [2, '2'], [3, '3'], [4, '4'], [6, '6']])}</label>
        <label class="field">Save downloads to${sel('save_to', [['device', 'The device that asked'], ['library', 'Library on this PC']])}</label>
        <label class="field">Default type${sel('default_mode', [['video', 'Video'], ['audio', 'Audio'], ['subtitles', 'Subtitles']])}</label>
        <label class="field">Default video quality${sel('default_quality', [['best', 'Best available'], ['2160', '4K (2160p)'], ['1440', '1440p'], ['1080', '1080p'], ['720', '720p'], ['480', '480p'], ['360', '360p']])}</label>
        <label class="field">Video container${sel('video_container', [['mp4', 'MP4'], ['mkv', 'MKV'], ['webm', 'WEBM']])}</label>
        <label class="field">Audio format${sel('audio_format', [['mp3', 'MP3'], ['m4a', 'M4A'], ['opus', 'OPUS'], ['flac', 'FLAC'], ['wav', 'WAV'], ['best', 'Original']])}</label>
        <label class="field">Audio quality${sel('audio_quality', [['320', '320 kbps'], ['256', '256 kbps'], ['192', '192 kbps'], ['128', '128 kbps'], ['best', 'VBR best']])}</label>
        <label class="field">Subtitle languages<input class="input" data-setting="subtitle_langs" value="${esc((s.subtitle_langs || []).join(', '))}" placeholder="en, es"></label>
      </div>
      <div style="margin-top:10px">
        ${ssw('playlist_subfolder', 'Playlist folders', 'Put each playlist in its own folder')}
        ${ssw('embed_thumbnail', 'Embed thumbnails by default', 'Cover image inside videos and songs')}
        ${ssw('embed_subs', 'Subtitles on by default', 'Turn on the subtitles option for new videos')}
        ${ssw('embed_metadata', 'Metadata by default', 'Title, artist and chapters')}
      </div>
    </div>

    <div class="card">
      <h2>Updates</h2>
      <div class="kv"><div class="k"><b>yt-dlp download engine</b><span>Updated automatically — no reinstall needed${libs.error ? ' · last check failed: ' + esc(libs.error) : ''}</span></div>
        <span class="ver">${esc(inst['yt-dlp'] || '?')}</span>${latest['yt-dlp'] && latest['yt-dlp'] !== inst['yt-dlp'] ? `<span class="small muted">→ ${esc(latest['yt-dlp'])}</span>` : ''}
        <button class="btn sm" data-act="check-updates" ${libs.checking ? 'disabled' : ''}>${libs.checking ? '<span class="loader" style="width:14px;height:14px"></span>' : I('refresh', 'sm')} Check now</button></div>
      ${libs.pending_reload ? `<div class="notice info">${I('info')}<div>A new yt-dlp is ready and will switch on as soon as the current downloads finish.</div></div>` : ''}
      <div class="kv"><div class="k"><b>YouTube helper (yt-dlp-ejs)</b><span>Solves YouTube's player challenges</span></div><span class="ver">${esc(inst['yt-dlp-ejs'] || '—')}</span></div>
      <div class="kv"><div class="k"><b>YouDown app</b><span>${au.available ? 'New version ' + esc(au.latest) + ' available' : 'You have the latest version'}</span></div>
        <span class="ver">${esc(au.current || st.version)}</span>
        ${au.available ? (S.local && au.asset ? `<button class="btn sm primary" data-act="app-update">${au.status === 'downloading' ? 'Downloading ' + Math.round(au.progress) + '%' : 'Update'}</button>` : `<a class="btn sm" href="${esc(au.url)}" target="_blank" rel="noopener">Download</a>`) : ''}</div>
      ${ssw('auto_update', 'Update yt-dlp automatically', 'Checks for new versions every few hours')}
      ${ssw('auto_update_app', 'Tell me about new YouDown versions', '')}
      <div class="section-title" style="margin-top:20px">Helper programs <span style="text-transform:none;letter-spacing:0;font-weight:500">— downloaded automatically</span></div>
      ${Object.entries(tools).map(([k, t]) => `<div class="kv"><div class="k"><b>${esc(t.label)}</b><span class="mono" style="word-break:break-all">${t.state === 'downloading' ? 'Downloading… ' + Math.round(t.progress) + '%' : t.state === 'installing' ? 'Installing…' : t.state === 'error' ? 'Error: ' + esc(t.error) : t.path ? esc(t.path) : (k === 'cloudflared' ? 'Installed when you turn on internet access' : 'Not installed yet')}</span></div>
        <span class="dot ${t.state === 'ready' ? 'ok' : t.state === 'error' ? 'err' : t.state === 'missing' ? '' : 'warn live'}"></span>
        ${isPC() ? `<button class="btn sm ghost" data-act="tool-install" data-v="${k}" ${['downloading', 'installing'].includes(t.state) ? 'disabled' : ''}>${I('refresh', 'sm')} ${t.path ? 'Reinstall' : 'Install'}</button>` : ''}</div>`).join('')}
    </div>

    <div class="card" id="gdrive-card">
      <div class="row"><h2 style="flex:1">Google Drive</h2>${g.connected ? `<span class="row small"><span class="dot ok"></span>${esc(g.email || 'Connected')}</span>` : ''}</div>
      ${g.connected ? `
        <p class="small muted">Use the <b>Google Drive</b> button on any file in your Library to upload it.</p>
        <div class="field-grid"><label class="field">Drive folder<input class="input" data-setting="gdrive_folder" value="${esc(s.gdrive_folder)}"></label></div>
        ${ssw('gdrive_share_link', 'Create a share link', 'Anyone with the link can view uploaded files')}
        <button class="btn danger sm" data-act="gdrive-disconnect">${I('logout', 'sm')} Disconnect</button>`
      : g.flow && g.flow.status === 'browser' ? `
        <p class="muted small">Finish signing in to Google in the tab that just opened, then come back here.</p>
        <div class="row small muted" style="margin:12px 0"><span class="loader" style="width:14px;height:14px"></span> Waiting for Google…</div>
        <div class="row wrap">${S.gdriveAuthUrl ? `<a class="btn sm" href="${esc(S.gdriveAuthUrl)}" target="_blank" rel="noopener">${I('external', 'sm')} Open the Google page again</a>` : ''}
        <button class="btn sm ghost" data-act="gdrive-connect">${I('refresh', 'sm')} Start over</button></div>`
      : g.flow && g.flow.status === 'pending' ? `
        <p class="muted small">On any device, open <a href="${esc(g.flow.verification_url)}" target="_blank" rel="noopener"><b>${esc(g.flow.verification_url)}</b></a>, sign in and enter this code:</p>
        <div class="code-box">${esc(g.flow.user_code)}</div>
        <div class="row small muted"><span class="loader" style="width:14px;height:14px"></span> Waiting for you to approve…</div>`
      : `
        ${g.flow && g.flow.error ? `<div class="notice" style="margin-bottom:12px">${I('alert')}<div>${esc(g.flow.error)}</div></div>` : ''}
        ${g.configured ? `<p class="small muted">Ready to connect your Google account${S.local ? '' : ' — do this once on the PC running YouDown'}.</p>
          <button class="btn primary" data-act="gdrive-connect">${I('cloud', 'sm')} Connect Google Drive</button>` : ''}
        <details class="adv" ${g.configured ? '' : 'open'}><summary>${I('chevron', 'sm')} ${g.configured ? 'Change API keys' : 'One-time setup (5 minutes)'}</summary>
          <ol class="steps">
            <li>Open <a href="https://console.cloud.google.com/apis/library/drive.googleapis.com" target="_blank" rel="noopener">Google Cloud Console</a>, create a project and <b>enable the Google Drive API</b>.</li>
            <li>Go to <i>APIs &amp; Services → OAuth consent screen</i>, choose <b>External</b>, fill in the app name, and add your Gmail as a <b>test user</b>.</li>
            <li>Go to <i>Credentials → Create credentials → OAuth client ID</i>, type <b>Desktop app</b>, and download the JSON file.</li>
            <li>Press <b>Import JSON file</b> below (or paste the ID and secret), then press Connect on this PC.</li>
          </ol>
          ${S.local ? `<div class="row" style="margin-top:12px"><button class="btn sm" data-act="gdrive-import">${I('folder', 'sm')} Import JSON file</button>
            <input type="file" id="gdrive-file" accept=".json,application/json" class="hidden"></div>` : ''}
          <div class="field-grid" style="margin-top:12px">
            <label class="field">Client ID<input class="input" data-setting="gdrive_client_id" value="${esc(s.gdrive_client_id)}" placeholder="…apps.googleusercontent.com" ${L ? 'disabled' : ''}></label>
            <label class="field">Client secret<input class="input" type="password" data-setting="gdrive_client_secret" placeholder="${s.gdrive_client_secret_set ? '•••••••• (saved)' : 'GOCSPX-…'}" ${L ? 'disabled' : ''}></label>
          </div>
        </details>
        <p class="tiny dim" style="margin-bottom:0">Tip: on a phone you can also use <b>Share</b> on a file and pick the Google Drive app.</p>`}
    </div>

    <div class="card">
      <h2>Security & access</h2>
      ${L ? '<p class="small muted">These settings can only be changed on the PC running YouDown.</p>' : ''}
      <div class="field-grid" style="margin-top:12px">
        <label class="field">PIN for other devices<input class="input mono" data-setting="pin" value="${esc(s.pin || '')}" inputmode="numeric" maxlength="12" ${L ? 'disabled placeholder="hidden"' : ''}></label>
        <label class="field">Server port<input class="input" data-setting="port" type="number" value="${esc(s.port)}" ${L ? 'disabled' : ''}></label>
      </div>
      <div style="margin-top:8px">
        ${ssw('require_pin_lan', 'Require PIN on my Wi-Fi', 'Internet access always requires the PIN', L)}
        ${ssw('auto_tunnel', 'Go online automatically', 'Turn on access from anywhere when YouDown starts', L)}
        <label class="field" style="margin:10px 0">Internet access provider
          <select class="input" data-setting="tunnel_provider" ${L ? 'disabled' : ''}>${[['auto', 'Automatic (Cloudflare, then localhost.run)'], ['cloudflare', 'Cloudflare only'], ['localhostrun', 'localhost.run only']].map(([v, l]) => `<option value="${v}" ${(s.tunnel_provider || 'auto') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        ${ssw('open_browser', 'Open the browser on start', '', L)}
      </div>
      <p class="tiny dim">Changing the PIN signs out all other devices. Port changes apply after a restart.</p>
    </div>

    <div class="card">
      <h2>Advanced</h2>
      <div class="field-grid" style="margin-top:12px">
        <label class="field">Use cookies from browser
          <select class="input" data-setting="cookies_browser" ${L ? 'disabled' : ''}>${[['', 'Off'], ['chrome', 'Chrome'], ['edge', 'Edge'], ['firefox', 'Firefox'], ['brave', 'Brave'], ['opera', 'Opera'], ['vivaldi', 'Vivaldi'], ['safari', 'Safari']].map(([v, l]) => `<option value="${v}" ${s.cookies_browser === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      </div>
      <p class="small muted">Lets YouDown download age-restricted or members-only videos you can watch while logged in. Close the browser first if it fails.</p>
      <div class="kv"><div class="k"><b>Server</b><span>${esc(st.hostname)} · port ${st.port} · ${esc(st.platform)}</span></div><span class="ver">v${esc(st.version)}</span></div>
    </div>
  </div>`;
}

let saveTimer = null;
const pending = {};
function saveSetting(k, v) {
  pending[k] = v;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    const body = Object.assign({}, pending);
    Object.keys(pending).forEach((x) => delete pending[x]);
    try {
      S.settings = await api('/api/settings', { body });
      if ('download_dir' in body) S.status = await api('/api/status');
      toast('Saved', 'ok', { id: 'saved', duration: 1500 });
    } catch (e) { toast(e.message, 'err'); }
  }, 450);
}

// ------------------------------------------------------------------ global event delegation
const ACT = {
  theme() {
    const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = t;
    localStorage.setItem('yd-theme', t);
    $$('[data-act=theme]').forEach((b) => { b.innerHTML = b.textContent.trim() ? I(themeIcon(), 'sm') + ' Theme' : I(themeIcon()); });
  },
  async logout() { await api('/api/auth/logout', { method: 'POST' }).catch(() => {}); S.authorized = false; render(); },
  async paste() {
    try {
      const t = await navigator.clipboard.readText();
      if (t) { $('#url').value = t.trim(); S.input = t.trim(); analyze(t); }
    } catch (_) {
      $('#url').focus();
      toast('Long-press the box and choose Paste', 'info', { icon: 'clipboard' });
    }
  },
  mode(el) { S.opts.mode = el.dataset.v; rerenderOpts(); },
  dest(el) {
    const v = el.dataset.v;
    const d = S.opts.destinations;
    if (v === 'drive' && !d.includes('drive') && !(S.status.gdrive || {}).connected) {
      toast('Connect Google Drive first', 'err', { icon: 'cloud', action: 'Settings', onAction: () => { location.hash = '#/settings'; setTimeout(() => $('#gdrive-card')?.scrollIntoView({ behavior: 'smooth' }), 150); } });
      return;
    }
    const i = d.indexOf(v);
    if (i >= 0) { if (d.length > 1) d.splice(i, 1); } else d.push(v);
    rerenderOpts();
  },
  'batch-folder'(el) { saveBatch(el.dataset.id); },
  'batch-zip'(el) { saveBatch(el.dataset.id, 'zip'); },
  'batch-files'(el) { saveBatch(el.dataset.id, 'files'); },
  'bulk-mode'(el) { S.bulk = el.dataset.v === '1'; localStorage.setItem('yd-bulk', S.bulk ? '1' : ''); renderPage(true); (S.bulk ? $('#bulk') : $('#url'))?.focus(); },
  async 'paste-bulk'() {
    try {
      const t = await navigator.clipboard.readText();
      if (t) { S.bulkText = (S.bulkText ? S.bulkText.trimEnd() + '\n' : '') + t.trim(); $('#bulk').value = S.bulkText; $('#bulk-count').textContent = bulkCount(); }
    } catch (_) { $('#bulk').focus(); toast('Long-press the box and choose Paste', 'info', { icon: 'clipboard' }); }
  },
  set(el) {
    setPath(S.opts, el.dataset.k, el.dataset.v);
    if (el.dataset.k === 'quality') S.opts.format_id = null;
    rerenderOpts();
  },
  lang(el) {
    const l = S.opts.subs.langs;
    const i = l.indexOf(el.dataset.v);
    if (i >= 0) l.splice(i, 1); else l.push(el.dataset.v);
    rerenderOpts();
  },
  'pick-format'(el) {
    const isVideo = el.dataset.video === '1';
    if (!isVideo) { S.opts.mode = 'audio'; toast('Audio formats are converted with the Audio options', 'info'); rerenderOpts(); return; }
    S.opts.format_id = el.dataset.v;
    S.opts.format_has_audio = el.dataset.audio === '1';
    rerenderOpts();
    $('#opts details.adv')?.setAttribute('open', '');
  },
  'clear-format'(el, e) { e.preventDefault(); S.opts.format_id = null; rerenderOpts(); },
  download() { startDownload(); },
  'load-playlist'() {
    const a = S.analysis;
    const url = a.playlist_id ? `https://www.youtube.com/playlist?list=${a.playlist_id}` : S.input;
    analyze(url, true);
  },
  'only-video'() { analyze(S.input, false); },
  'pl-toggle'(el, e) {
    if (e.target.closest('[data-act=pl-open]')) return;
    const i = +el.dataset.i;
    if (S.plSel.has(i)) S.plSel.delete(i); else S.plSel.add(i);
    el.classList.toggle('on', S.plSel.has(i));
    $('#pl-count').textContent = S.plSel.size;
    rerenderOpts();
  },
  'pl-all'() {
    const a = S.analysis;
    const allOn = a.entries.every((e) => S.plSel.has(e.index));
    S.plSel = new Set(allOn ? [] : a.entries.map((e) => e.index));
    rerenderResult();
  },
  'pl-open'(el, e) { e.stopPropagation(); S.input = el.dataset.url; const u = $('#url'); if (u) u.value = el.dataset.url; analyze(el.dataset.url, false); },
  'job-cancel'(el) { api(`/api/jobs/${el.dataset.id}/cancel`, { method: 'POST' }); },
  'job-retry'(el) { api(`/api/jobs/${el.dataset.id}/retry`, { method: 'POST' }); },
  async 'job-keep'(el) {
    try { await api(`/api/jobs/${el.dataset.id}/keep`, { method: 'POST' }); toast('Kept in the library', 'ok', { icon: 'grid' }); } catch (e) { toast(e.message, 'err'); }
  },
  'job-remove'(el) { api(`/api/jobs/${el.dataset.id}`, { method: 'DELETE' }); },
  'clear-done'() { api('/api/jobs/clear', { method: 'POST' }); },
  async 'cancel-all'() { if (await confirmBox('Cancel all downloads?', 'Every queued and running download will be stopped.', 'Cancel all', true)) api('/api/jobs/cancel-all', { method: 'POST' }); },
  'open-item'(el) { openItem(el.dataset.id); },
  'open-folder'(el, e) { e.preventDefault(); api('/api/open-folder', { method: 'POST' }).catch((err) => toast(err.message, 'err')); },
  'lib-filter'(el) { S.libFilter = el.dataset.v; $$('[data-act=lib-filter]').forEach((b) => b.classList.toggle('on', b === el)); renderLibraryGrid(); },
  copy(el) { copyText(el.dataset.v); },
  async tunnel(el) {
    try {
      S.status.tunnel = await api(el.checked ? '/api/tunnel/start' : '/api/tunnel/stop', { method: 'POST' });
      renderPage(true); updateFoot();
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'dev-rename'() {
    S.deviceName = $('#dev-name').value.trim() || guessDeviceName();
    localStorage.setItem('yd-device-name', S.deviceName);
    await registerDevice();
    toast('Device name saved', 'ok');
  },
  'send-pick'(el) { sendPicker(el.dataset.id); },
  async 'check-updates'() { S.status.libs = await api('/api/update/check', { method: 'POST' }); S.status.libs.checking = true; renderPage(true); },
  async 'app-update'() {
    if (AND && S.status.app_update && S.status.app_update.asset) { AND.openUrl(S.status.app_update.asset); return; }
    try { S.status.app_update = await api('/api/update/app', { method: 'POST' }); if (S.status.app_update.error) toast(S.status.app_update.error, 'err'); } catch (e) { toast(e.message, 'err'); } },
  'tool-install'(el) { api(`/api/tools/${el.dataset.v}/install`, { method: 'POST' }).then(() => toast('Downloading…', 'info')); },
  async 'gdrive-connect'() {
    const win = S.local && !AND ? window.open('about:blank', '_blank') : null;  // open now so popup blockers allow it
    try {
      const r = await api('/api/gdrive/connect', { method: 'POST' });
      if (r.auth_url) {
        S.gdriveAuthUrl = r.auth_url;
        if (AND) AND.openUrl(r.auth_url);
        else if (win) win.location = r.auth_url; else window.open(r.auth_url, '_blank');
      } else if (win) win.close();
      S.status.gdrive = r;
      renderPage(true);
    } catch (e) { if (win) win.close(); toast(e.message, 'err'); }
  },
  'gdrive-import'() { $('#gdrive-file').click(); },
  async 'gdrive-disconnect'() { S.status.gdrive = await api('/api/gdrive/disconnect', { method: 'POST' }); renderPage(true); },
};

document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-act]');
  if (!el || el.tagName === 'INPUT') return;
  const fn = ACT[el.dataset.act];
  if (fn) fn(el, e);
});

document.addEventListener('change', async (e) => {
  const el = e.target;
  if (el.id === 'gdrive-file' && el.files[0]) {
    try {
      S.status.gdrive = await api('/api/gdrive/import', { body: { json: await el.files[0].text() } });
      S.settings = await api('/api/settings');
      toast('Google key imported — now press Connect', 'ok', { icon: 'cloud' });
      renderPage(true);
    } catch (err) { toast(err.message, 'err'); }
    return;
  }
  if (el.dataset.act === 'tunnel') { ACT.tunnel(el); return; }
  if (el.dataset.model) {
    const v = el.type === 'checkbox' ? el.checked : el.value;
    setPath(S.opts, el.dataset.model, v);
    if (el.dataset.model === 'subs_on' && v && !S.opts.subs.langs.length) {
      const a = S.analysis;
      const first = a && a.subtitles ? (a.subtitles[0] || a.auto_subtitles[0]) : { code: 'en' };
      if (first) S.opts.subs.langs = [first.code];
    }
    rerenderOpts();
    return;
  }
  if (el.dataset.setting) {
    const k = el.dataset.setting;
    let v = el.type === 'checkbox' ? el.checked : el.value;
    if (k === 'concurrent' || k === 'port') v = parseInt(v, 10);
    if (k === 'subtitle_langs') v = v.split(',').map((x) => x.trim()).filter(Boolean);
    if (k === 'gdrive_client_secret' && !v) return;
    S.settings[k] = v;
    saveSetting(k, v);
    if (k.startsWith('gdrive_client')) setTimeout(async () => { S.status = await api('/api/status'); renderPage(true); }, 900);
  }
});

document.addEventListener('input', (e) => {
  const el = e.target;
  if (el.id === 'pl-filter') {
    S.plFilter = el.value;
    const pos = el.selectionStart;
    rerenderResult();
    const n = $('#pl-filter'); n.focus(); n.setSelectionRange(pos, pos);
  } else if (el.id === 'lib-q') {
    S.libQuery = el.value; renderLibraryGrid();
  } else if (el.id === 'lang-filter') {
    S.langFilter = el.value;
    const pos = el.selectionStart;
    rerenderOpts();
    const n = $('#lang-filter'); if (n) { n.focus(); n.setSelectionRange(pos, pos); }
  }
});

// drop a link anywhere on the page
document.addEventListener('dragover', (e) => e.preventDefault());
document.addEventListener('drop', (e) => {
  const t = e.dataTransfer.getData('text/uri-list') || e.dataTransfer.getData('text/plain');
  if (t && S.authorized) {
    e.preventDefault();
    location.hash = '#/download';
    S.input = t.trim();
    setTimeout(() => { const u = $('#url'); if (u) u.value = S.input; analyze(S.input); }, 30);
  }
});

S.route = (location.hash.replace(/^#\/?/, '') || 'download').split('?')[0];
boot();
})();
