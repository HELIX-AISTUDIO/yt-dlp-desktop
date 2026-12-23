import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const html = fs.readFileSync(path.join(ROOT, 'web', 'index.html'), 'utf8');
const js = fs.readFileSync(path.join(ROOT, 'web', 'app.js'), 'utf8');

const dom = new JSDOM(html, { url: 'file:///index.html', runScripts: 'outside-only', pretendToBeVisual: true });
const { window } = dom;
const { document } = window;

const calls = [];
const mockApi = {
  bootstrap: async () => ({ app: { name: 'yt-dlp', version: '1.3.6' }, settings: {}, platforms: { groups: [] }, extractors: { total: 0, broken: 0, working: 0, items: [] }, login: { active: false, platforms: {} }, browser_labels: {}, ui: {}, ytdlp_ok: true, autostart_enabled: false, taskbar_pinned: false, interrupted_jobs: 0 }),
  save_settings: async (patch) => ({ ok: true, settings: { ...window.__test.state.settings, ...patch } }),
  save_last_page: async () => ({ ok: true }),
  poll: async () => ({ jobs: [] }),
  login_profiles: async () => ({ platforms: [] }),
  parse_url: async () => ({ ok: true, kind: 'video', url: 'https://example.test/v', title: 't', uploader: 'u', qualities: [{ label: '1080p', selector: 'bv*+ba/b', height: 1080 }], has_subtitles: true, extractor: 'Generic' }),
  clipboard_peek: async () => { calls.push('clipboard_peek'); return { ok: true, urls: ['https://example.test/v'], count: 1, sig: 's' }; },
  clipboard_dismiss: async () => ({ ok: true }),
  extract_batch_links: async () => ({ ok: true, urls: ['https://example.test/a'], count: 1, total: 1, truncated: false }),
  start_downloads: async (items) => { calls.push(['start_downloads', items]); return { ok: true, ids: ['j1'] }; },
};
window.pywebview = { api: new Proxy(mockApi, { get: (t, k) => (k in t ? t[k] : async () => ({ ok: true })) }) };
window.eval(js + '\n;window.__test = { state, esc, safeThumb, safeColor, safeLogo, parseSections, jobHtml, renderJobs, renderBatch, showParseError, platCardHtml, loginState, renderLoginStatus, renderLoginProfiles, refreshLoginOverview, checkLoginHealth, doParse, clipTick, openWelcome, closeWelcome, closeClipPrompt, queueBatchDownload, renderUpdateSection };');
const T = window.__test;
T.state.boot = {
  app: { version: '1.3.6' },
  settings: { ...T.state.settings },
  platforms: { groups: [] },
  extractors: { total: 0, working: 0, broken: 0, items: [] },
  login: { active: false, platforms: {} },
  ui: {},
  ytdlp_ok: true,
  autostart_enabled: false,
  taskbar_pinned: false,
  interrupted_jobs: 0,
};
T.state.settings = { theme: 'light', audio_format: 'mp3', subtitles: false, clipboard_watch: true, ...T.state.settings };
T.state.updateInfo = null;
T.state.updatePhase = 'idle';
T.state.jobs = [];
T.state.jobsJson = '';
T.state.batch = null;

const results = [];
async function test(name, fn) {
  try {
    await fn();
    results.push(['ok', name]);
  } catch (e) {
    results.push(['FAIL', name, e && e.stack ? e.stack : String(e)]);
    process.exitCode = 1;
  }
}
const el = (sel) => document.querySelector(sel);
const text = (node) => (node ? node.textContent : '');

await test('esc / URL / color / logo sanitizer', () => {
  assert.equal(T.esc(`<img src=x onerror="alert(1)">`), '&lt;img src=x onerror=&quot;alert(1)&quot;&gt;');
  assert.equal(T.safeThumb('javascript:alert(1)'), '');
  assert.equal(T.safeThumb('file:///C:/a.png'), '');
  assert.equal(T.safeThumb('http://x/a.png'), '');
  assert.equal(T.safeThumb('https://i.example/a.jpg'), 'https://i.example/a.jpg');
  assert.equal(T.safeColor('red;background:url(x)'), '#8f8f8f');
  assert.equal(T.safeLogo('../secret.png'), '');
  assert.equal(T.safeLogo('bilibili.svg'), 'bilibili.svg');
});

await test('parseSections strict validation', () => {
  assert.equal(T.parseSections('00:30-02:10').ok, true);
  assert.equal(T.parseSections('00:99-00:10').ok, false);
  assert.equal(T.parseSections('02:00-01:00').ok, false);
  assert.equal(T.parseSections('').value, '');
});

await test('jobHtml escapes untrusted fields and filters thumbnails', () => {
  const job = {
    id: 'j1', status: 'error', percent: 0, title: '<img src=x onerror=1>Bad', uploader: '"><script>x</script>',
    quality_label: '1080p', thumbnail: 'javascript:alert(1)', filepath: 'C:\\x\\"y.mp4',
    error: '<b>ERR</b>', detail: '<script>evil()</script>', error_action: 'login', stage: '3 秒后自动重试（第 1 次）',
  };
  const wrap = document.createElement('div');
  wrap.innerHTML = T.jobHtml(job);
  assert.equal(wrap.querySelectorAll('script').length, 0);
  assert.equal(wrap.querySelectorAll('img').length, 0);
  assert.equal(wrap.querySelector('.job-card').dataset.id, 'j1');
  assert.match(wrap.textContent, /<img src=x onerror=1>Bad/);
  assert.match(wrap.textContent, /秒后自动重试/);
  assert.ok(wrap.textContent.includes('停止重试'));
  assert.ok(wrap.textContent.includes('去登录'));
});

await test('renderJobs preserves open details and focus across polling re-render', () => {
  T.state.jobFilter = 'all';
  T.state.prevStatus = {};
  T.state.jobs = [
    { id: 'e1', status: 'error', percent: 0, title: 'bad', uploader: 'u', quality_label: 'q', error: 'ERR', detail: 'trace-1', error_action: '', thumbnail: '' },
    { id: 'r1', status: 'running', percent: 10, title: 'run', uploader: 'u', quality_label: 'q', speed: '1 MB/s', eta: '00:10', downloaded: 1, total: 10, thumbnail: '' },
  ];
  T.renderJobs();
  const detail = el('#jobList .job-detail');
  assert.ok(detail);
  detail.open = true;
  const btn = el('#jobList [data-job-action="resume"]');
  assert.ok(btn);
  btn.focus();
  assert.equal(document.activeElement.dataset.id, 'e1');
  T.state.jobs = [
    { ...T.state.jobs[0] },
    { ...T.state.jobs[1], percent: 20, speed: '2 MB/s' },
  ];
  T.renderJobs();
  assert.equal(el('#jobList .job-detail').open, true);
  assert.equal(document.activeElement.dataset.id, 'e1');
  assert.equal(document.activeElement.dataset.jobAction, 'resume');
});

await test('showParseError gives actionable buttons for drm/disk and escapes content', () => {
  T.showParseError({ error: '<img src=x onerror=1>bad', detail: '<script>x</script>', error_kind: 'drm', error_action: '' });
  const box = el('#parseError');
  assert.equal(box.querySelectorAll('script').length, 0);
  assert.equal(box.querySelectorAll('img').length, 0);
  assert.match(box.textContent, /<img src=x onerror=1>bad/);
  assert.ok(box.textContent.includes('查看不支持说明'));
  T.showParseError({ error: 'disk full', error_kind: 'disk', error_action: 'output', detail: '' });
  assert.ok(box.textContent.includes('更改保存位置'));
  assert.ok(!box.textContent.includes('查看不支持说明'));
});

await test('login badges distinguish verified / expired / unverified', () => {
  T.state.loginInfo = { active: true, platforms: { '哔哩哔哩': 1, 'YouTube': 1, '抖音': 1 } };
  T.state.health = {
    '哔哩哔哩': { checked: true, valid: true, account: 'tester' },
    'YouTube': { checked: true, valid: false, reason: 'expired' },
    '抖音': { checked: false, valid: null, reason: 'unsupported' },
  };
  T.state.settings.cookie_mode = 'file';
  T.state.settings.cookies_file = 'cookies.txt';
  T.state.settings.login_origin = 'file';
  T.renderLoginStatus();
  assert.match(text(el('#loginTag')), /已验证 1 个平台/);
  assert.ok(text(el('#loginStatusRow')).includes('未在线验证'));
  assert.equal(document.querySelector('#loginTag').classList.contains('hidden'), false);
  const bili = T.platCardHtml({ name: '哔哩哔哩', domain: 'bilibili.com', login_url: 'https://x', login: true });
  const yt = T.platCardHtml({ name: 'YouTube', domain: 'youtube.com', login_url: 'https://x', login: true });
  const dy = T.platCardHtml({ name: '抖音', domain: 'douyin.com', login_url: 'https://x', login: true });
  assert.ok(bili.includes('已验证'));
  assert.ok(yt.includes('已失效/过期'));
  assert.ok(dy.includes('已保存（未验证）'));
});

await test('renderBatch exposes modes/stop/sections and filters thumbnail', () => {
  T.state.batchOpts = { quality: 'auto', mode: 'video', subs: false, sections: '' };
  T.state.batch = {
    items: [{ url: 'https://example.test/v', status: 'ok', data: { title: 't', uploader: 'u', thumbnail: 'javascript:x', qualities: [{ label: '1080p' }] }, checked: true, error: '', token: '' }],
    busy: true, canceled: false, total: 1, truncated: false, grandTotal: 1,
  };
  T.renderBatch();
  assert.ok(el('#btnBatchStop'));
  assert.equal(el('#batchMode').options.length, 4);
  assert.ok(el('#batchSection'));
  assert.ok(el('#batchSubs'));
  assert.equal(el('#batchArea img[src^="javascript"]'), null);
});

await test('single parse does not clear existing batch result', async () => {
  T.state.batch = {
    items: [{ url: 'https://example.test/a', status: 'ok', data: { title: 'a' }, checked: true, error: '', token: '' }],
    busy: false, canceled: false, total: 1, truncated: false, grandTotal: 1,
  };
  el('#urlInput').value = 'https://example.test/v';
  await T.doParse();
  assert.ok(T.state.batch, 'batch must remain after single parse');
  assert.equal(T.state.batch.items.length, 1);
  assert.equal(T.state.result.kind, 'video');
});

await test('clipboard watcher yields to modal and honors global switch', async () => {
  const oldFocus = document.hasFocus;
  document.hasFocus = () => true;
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
  calls.length = 0;
  T.openWelcome();
  await T.clipTick();
  assert.deepEqual(calls, [], 'no clipboard peek while welcome modal open');
  T.closeWelcome(false);
  T.state.settings.clipboard_watch = false;
  await T.clipTick();
  assert.deepEqual(calls, [], 'no clipboard peek when disabled');
  T.state.settings.clipboard_watch = true;
  await T.clipTick();
  assert.deepEqual(calls, ['clipboard_peek']);
  document.hasFocus = oldFocus;
});

await test('renderUpdateSection shows skipped state and clear-skip button', () => {
  T.state.updateInfo = { ok: true, has_update: true, latest: '9.9.9', notes: ['fix'], published_at: '2026-12-23', update_size: 100 };
  T.state.settings.update_skipped_version = '9.9.9';
  T.state.updatePhase = 'idle';
  T.renderUpdateSection();
  assert.match(text(el('#appUpdateStatus')), /已跳过自动提醒/);
  assert.equal(el('#btnClearSkip').classList.contains('hidden'), false);
  T.state.settings.update_skipped_version = '';
  T.renderUpdateSection();
  assert.equal(el('#btnClearSkip').classList.contains('hidden'), true);
});

await test('malicious update notes are escaped', () => {
  T.state.updateInfo.notes = ['<img src=x onerror=alert(1)>'];
  T.renderUpdateSection();
  const notes = el('#appUpdateNotes');
  assert.equal(notes.querySelectorAll('img').length, 0);
  assert.ok(text(notes).includes('<img src=x onerror=alert(1)>'));
});

await test('batch opt-row nodes/focus survive status redraws', () => {
  T.state.batchOpts = { quality: 'auto', mode: 'video', subs: false, sections: '' };
  T.state.batch = {
    items: [{ url: 'https://example.test/v1', status: 'parsing', data: null, checked: false, error: '', token: 't1' }],
    busy: true, canceled: false, total: 2, truncated: false, grandTotal: 2,
  };
  T.renderBatch(true);
  const sec = el('#batchSection'), mode = el('#batchMode'), qual = el('#batchQuality');
  sec.value = '00:30-';
  sec.oninput();
  sec.focus();
  assert.equal(document.activeElement, sec);
  T.state.batch.items[0].status = 'ok';
  T.state.batch.items.push({ url: 'https://example.test/v2', status: 'ok', checked: true, data: { title: 'v2' }, error: '', token: '' });
  T.renderBatch(); // default partial update
  assert.equal(el('#batchSection'), sec, 'section input node must not be recreated');
  assert.equal(el('#batchMode'), mode);
  assert.equal(el('#batchQuality'), qual);
  assert.equal(document.activeElement, sec, 'focus must stay in section input');
  assert.equal(sec.value, '00:30-');
  qual.focus();
  T.renderBatch();
  assert.equal(document.activeElement, qual, 'open/select focus must not be lost');
});

await test('switching profile or overview refresh clears stale verified badge', async () => {
  T.state.health = { '哔哩哔哩': { checked: true, valid: true, account: 'A' } };
  T.state.loginInfo = { active: true, platforms: { '哔哩哔哩': 2 } };
  T.state.settings.cookie_mode = 'file';
  mockApi.login_profiles = async () => ({ platforms: [{ platform: '哔哩哔哩', profiles: [
    { id: 'p11111111', label: 'A', active: true, saved_at: '' },
    { id: 'p22222222', label: 'B', active: false, saved_at: '' },
  ] }] });
  mockApi.switch_profile = async () => ({ ok: true, settings: T.state.settings, overview: { active: true, platforms: { '哔哩哔哩': 1 } } });
  await T.renderLoginProfiles();
  const sel = el('#loginProfiles .lp-sel');
  assert.ok(sel);
  sel.value = 'p22222222';
  await sel.onchange();
  assert.equal(Object.keys(T.state.health).length, 0);
  assert.ok(T.platCardHtml({ name: '哔哩哔哩', domain: 'bilibili.com' }).includes('已保存（未验证）'));
  // Overview refresh also clears.
  T.state.health = { '哔哩哔哩': { checked: true, valid: true } };
  mockApi.login_overview = async () => ({ active: true, platforms: { '哔哩哔哩': 1 }, settings: T.state.settings });
  await T.refreshLoginOverview();
  assert.equal(Object.keys(T.state.health).length, 0);
  delete mockApi.login_profiles;
  delete mockApi.switch_profile;
  delete mockApi.login_overview;
});

await test('clipboard peek resolving after modal opens does not stack prompt', async () => {
  const oldFocus = document.hasFocus;
  document.hasFocus = () => true;
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
  T.state.settings.clipboard_watch = true;
  T.state.batch = null;
  T.state.parsing = false;
  T.closeWelcome(false);
  let release;
  mockApi.clipboard_peek = () => new Promise((res) => { release = res; });
  const running = T.clipTick();
  T.openWelcome();
  release({ ok: true, urls: ['https://example.test/new'], count: 1, sig: 'new' });
  await running;
  assert.equal(el('#clipModal').classList.contains('hidden'), true, 'clip modal must not appear over open welcome modal');
  T.closeWelcome(false);
  delete mockApi.clipboard_peek;
  document.hasFocus = oldFocus;
});

for (const [status, name, extra] of results) {
  console.log(status, name);
  if (extra) console.error(extra);
}
console.log(`${results.filter((r) => r[0] === 'ok').length}/${results.length} frontend tests passed`);
process.exit(results.some((r) => r[0] === 'FAIL') ? 1 : 0);
