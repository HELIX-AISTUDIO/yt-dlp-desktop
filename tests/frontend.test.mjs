import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const html = fs.readFileSync(path.join(ROOT, 'web', 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(ROOT, 'web', 'style.css'), 'utf8');
const js = fs.readFileSync(path.join(ROOT, 'web', 'app.js'), 'utf8');

const dom = new JSDOM(html, { url: 'file:///index.html', runScripts: 'outside-only', pretendToBeVisual: true });
const { window } = dom;
const { document } = window;

const calls = [];
const mockApi = {
  bootstrap: async () => ({ app: { name: 'yt-dlp', version: '1.3.9' }, settings: {}, platforms: { groups: [] }, extractors: { total: 0, broken: 0, working: 0, items: [] }, login: { active: false, platforms: {} }, browser_labels: {}, ui: {}, ytdlp_ok: true, autostart_enabled: false, taskbar_pinned: false, interrupted_jobs: 0 }),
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
window.eval(js + '\n;window.__test = { state, esc, safeThumb, safeColor, safeLogo, parseSections, jobHtml, renderJobs, renderBatch, showParseError, platCardHtml, loginState, renderLoginStatus, renderLoginProfiles, refreshLoginOverview, checkLoginHealth, doParse, clipTick, openWelcome, closeWelcome, welcomeNext, welcomePrev, appConfirm, resolveConfirm, closeClipPrompt, queueBatchDownload, queueDownload, pollOnce, pollEnvStatusAsync, renderUpdateSection, modalStack, getTopModal, anyModalOpen, openCloseModal, closeCloseModal, openUpdateModal, closeUpdateModal, openLoginWizard, closeLoginWizard, checkAppUpdate, handleGlobalPaste, extractLocalSupportedLinks, runBatchFromText, toast, switchPage, setUrlMode, bindKeys, bindNav, bindUrlModes, bindDownload, bindSettings, bindExtraSettings, bindJobTools, bindCloseModal, bindConfirm, bindWelcome, pickPreferredQualityIdx, resolvePreferredMode, cardStructSig, tryBoot, flushPendingUpdateModal, maybeCheckUpdateOnResume, applySettingsToUI, renderSideFoot, renderWizard, openLoginChoice, WIZ, systemBrowserPoll, startLocalBrowserScan };');
const T = window.__test;
T.state.boot = {
  app: { version: '1.3.9' },
  settings: { ...T.state.settings },
  platforms: { groups: [] },
  extractors: { total: 0, working: 0, broken: 0, items: [] },
  login: { active: false, platforms: {} },
  ui: {},
  ytdlp_ok: true,
  ytdlp_version: '2026.12.12',
  ffmpeg_ok: true,
  ffmpeg_version: '9.0.2',
  runtimes: [{ name: 'deno', path: 'C:\\bin\\deno.exe' }],
  webview2_version: '131.0.2903.99',
  portable: true,
  frozen: true,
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

await test('welcome guide has dependency/tools step with bundled vs missing states and official links', async () => {
  const oldBoot = { ...T.state.boot };
  try {
    T.state.boot = {
      ...oldBoot, ytdlp_ok: true, ytdlp_version: '2026.12.12', ffmpeg_ok: true, ffmpeg_version: '9.0.2',
      runtimes: [{ name: 'deno', path: '/x/deno.exe' }], webview2_version: '131.0.1.1', portable: true, frozen: true,
    };
    T.openWelcome();
    assert.equal(el('#welcomeSteps').querySelectorAll('.guide-step').length, 4);
    assert.equal(el('#welcomeDots').querySelectorAll('i').length, 4);
    assert.equal(el('#welcomeSteps').querySelectorAll('.guide-step')[0].classList.contains('current'), true);
    const envText = text(el('#welcomeEnv'));
    assert.ok(el('#welcomeEnv .env-ready') && envText.includes('环境已就绪，直接粘贴视频链接就能用'), 'all-ready state shows calm ready banner');
    const det = el('#welcomeEnv .env-details');
    assert.ok(det && !det.hasAttribute('open'), 'technical component details collapsed by default when all ready');
    assert.ok(envText.includes('已内置'), 'should show bundled tag for built-in tools');
    assert.ok(envText.includes('无需安装 Python'), 'should explain portable needs no Python install');
    assert.ok(envText.includes('系统已安装'), 'should show installed WebView2 version');
    assert.equal(el('#welcomeEnv [data-env-act="webview2-dl"]'), null, 'no WebView2 download button when installed');
    T.welcomeNext();
    T.welcomeNext();
    T.welcomeNext();
    assert.equal(el('#welcomeSteps').querySelectorAll('.guide-step')[3].classList.contains('current'), true);
    assert.equal(el('#btnWelcomeDone').classList.contains('hidden'), false);
    assert.equal(el('#btnWelcomeNext').classList.contains('hidden'), true);
    T.welcomePrev();
    assert.equal(el('#welcomeSteps').querySelectorAll('.guide-step')[2].classList.contains('current'), true);
    T.closeWelcome(false);

    T.state.boot = { ...oldBoot, ytdlp_ok: false, ffmpeg_ok: false, runtimes: [], webview2_version: '', portable: false, frozen: false };
    T.openWelcome();
    assert.equal(el('#welcomeEnv .env-ready'), null, 'missing components must NOT show ready banner');
    assert.equal(el('#welcomeEnv .env-details'), null, 'missing components shown directly without collapsing');
    const env2 = text(el('#welcomeEnv'));
    assert.ok(env2.includes('未检测到') && env2.includes('Python 3.12'), 'source/missing mode shows actionable install info');
    assert.ok(el('#welcomeEnv [data-env-act="webview2-dl"]') && el('#welcomeEnv [data-env-act="deno-dl"]'));
    const opened = [];
    const oldOpen = mockApi.open_url;
    mockApi.open_url = async (u) => { opened.push(u); return true; };
    await el('#welcomeEnv [data-env-act="webview2-dl"]').onclick();
    assert.deepEqual(opened, ['https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/']);
    mockApi.open_url = oldOpen;
    T.closeWelcome(false);
  } finally {
    T.closeWelcome(false);
    T.state.boot = oldBoot;
  }
});

await test('nested modals restore focus per modal layer without clobbering', async () => {
  const outerBtn = el('#btnHelp');
  assert.ok(outerBtn);
  outerBtn.focus();
  assert.equal(document.activeElement, outerBtn);
  T.openWelcome();
  const innerBtn = el('#btnWelcomeNext');
  innerBtn.focus();
  assert.equal(document.activeElement, innerBtn);
  const p = T.appConfirm({ title: '确认？', message: '嵌套测试' });
  assert.equal(el('#confirmModal').classList.contains('hidden'), false);
  T.resolveConfirm(true);
  assert.equal(await p, true);
  assert.equal(el('#confirmModal').classList.contains('hidden'), true);
  assert.equal(document.activeElement, innerBtn, 'closing confirm must restore focus to inner button inside welcome modal');
  T.closeWelcome(false);
  assert.equal(document.activeElement, outerBtn, 'closing outer modal must still restore original outer trigger');
});

await test('hongguo parse error offers site button and platform card shows honest note', async () => {
  const opened = [];
  const oldOpen = mockApi.open_url;
  mockApi.open_url = async (u) => { opened.push(u); return true; };
  try {
    T.showParseError({
      ok: false,
      error: '红果短剧详情页/分享页暂不能直接解析下载（动态签名加密流）',
      detail: '可行替代方式：打开红果网页版，或使用公开直链',
      error_kind: 'unsupported',
      error_action: 'hongguo',
      login: false,
    });
    assert.equal(el('#parseError').classList.contains('hidden'), false);
    const siteBtn = el('#parseError [data-err-action="hongguo-site"]');
    assert.ok(siteBtn);
    const det = el('#parseError .alert-detail');
    assert.ok(det.hasAttribute('open'), 'hongguo guidance details should be open by default');
    assert.equal(text(det.querySelector('summary')), '说明与替代方式');
    await siteBtn.onclick();
    assert.deepEqual(opened, ['https://hongguoduanju.com/']);

    const card = T.platCardHtml({
      name: '红果短剧', domain: 'hongguoduanju.com',
      note: '免费短剧/漫剧；支持官网与分享短链识别；正片为签名加密流暂不支持直接解析',
      logo: 'hongguo.png', url: 'https://hongguoduanju.com', login: false, login_url: '',
    });
    assert.ok(card.includes('logos/hongguo.png') && card.includes('红果短剧'));
    assert.ok(card.includes('暂不支持直接解析') && !card.includes('data-login-plat'));
  } finally {
    mockApi.open_url = oldOpen;
    el('#parseError').classList.add('hidden');
  }
});

// Bind interactive listeners once for the deep-polish regression suite
T.bindConfirm();
T.bindDownload();
T.bindUrlModes();
T.bindCloseModal();
T.bindSettings();
T.bindExtraSettings();
T.bindWelcome();
T.bindKeys();

const clearToasts = () => { const box = el('#toasts'); if (box) box.innerHTML = ''; };
const toastItems = () => Array.from(document.querySelectorAll('#toasts .toast')).map((n) => ({ cls: n.className, text: n.textContent }));

await test('modalStack dynamic z-index, Esc/Tab top-only, focus trap/restore, and auto-update suppression', async () => {
  const savedOnboarded = T.state.settings.onboarded;
  const oldCheck = mockApi.check_update;
  try {
    T.state.settings.onboarded = false;
    const trigger = el('#btnHelp');
    trigger.focus();
    T.openWelcome();
    const wm = el('#welcomeModal');
    const cm = el('#closeModal');
    assert.equal(wm.classList.contains('hidden'), false);
    assert.equal(wm.style.zIndex, '900');
    assert.ok(wm.contains(document.activeElement), 'opening welcomeModal must move focus inside modal');

    // Auto update check while welcomeModal is open must NOT stack updateModal
    mockApi.check_update = async () => ({ ok: true, has_update: true, current: '1.3.9', latest: '9.9.9', notes: ['n1'] });
    await T.checkAppUpdate(false);
    assert.equal(el('#updateModal').classList.contains('hidden'), true, 'auto check must not stack updateModal over open modal');
    assert.equal(el('#navUpdateBadge').classList.contains('hidden'), false, 'sidebar update badge should reflect available update');

    // __onCloseRequest pushes closeModal on top of welcomeModal with higher z-index and moves focus into closeModal
    window.__onCloseRequest();
    assert.equal(cm.classList.contains('hidden'), false);
    assert.ok(Number(cm.style.zIndex) > Number(wm.style.zIndex), 'closeModal zIndex must exceed welcomeModal');
    assert.equal(T.getTopModal(), cm);
    assert.ok(cm.contains(document.activeElement), 'closeModal must receive focus on open');
    assert.equal(document.activeElement.id, 'btnCloseTray');

    // Tab trap strictly cycles inside top modal (#closeModal)
    el('#btnCloseTray').focus();
    const tabEv = new window.KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    document.dispatchEvent(tabEv);
    assert.equal(tabEv.defaultPrevented, true, 'Tab at last focusable of top modal must wrap');
    assert.ok(cm.contains(document.activeElement), 'Tab must stay trapped inside top modal');
    assert.equal(document.activeElement.id, 'btnCloseX');

    // Shift+Tab from first focusable wraps back to last focusable of top modal
    const sTabEv = new window.KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    document.dispatchEvent(sTabEv);
    assert.equal(sTabEv.defaultPrevented, true);
    assert.equal(document.activeElement.id, 'btnCloseTray');

    // Esc closes ONLY top modal (closeModal); welcomeModal remains open and onboarded stays false
    document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    assert.equal(cm.classList.contains('hidden'), true, 'Esc must close top closeModal');
    assert.equal(wm.classList.contains('hidden'), false, 'underlying welcomeModal must stay open');
    assert.equal(T.state.settings.onboarded, false, 'onboarded must NOT be marked true while welcomeModal was covered');
    assert.ok(wm.contains(document.activeElement), 'focus must return inside welcomeModal');

    // If a child confirm modal opens while focus was artificially on a background button, closing confirm keeps focus in parent modal
    trigger.focus();
    const p = T.appConfirm({ title: '子确认', message: '焦点保护' });
    assert.equal(el('#confirmModal').classList.contains('hidden'), false);
    assert.ok(Number(el('#confirmModal').style.zIndex) > Number(wm.style.zIndex));
    assert.ok(el('#confirmModal').contains(document.activeElement));
    document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    assert.equal(await p, false);
    assert.ok(wm.contains(document.activeElement), 'closing child confirm must NOT drop focus back to background while parent modal is open');

    // Now welcomeModal is top: Esc closes it, marks onboarded=true, and restores focus to main-document trigger
    document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    assert.equal(wm.classList.contains('hidden'), true);
    assert.equal(T.state.settings.onboarded, true);
    assert.equal(document.activeElement, trigger);

    // Re-pushing an already-open modal moves it to top with higher z-index
    T.openCloseModal();
    T.openUpdateModal({ ok: true, has_update: true, latest: '9.9.9', notes: ['x'] });
    assert.ok(Number(el('#updateModal').style.zIndex) > Number(cm.style.zIndex));
    T.openCloseModal();
    assert.equal(T.getTopModal(), cm);
    assert.ok(Number(cm.style.zIndex) > Number(el('#updateModal').style.zIndex));
    T.closeCloseModal();
    T.closeUpdateModal(false);
  } finally {
    T.closeCloseModal();
    T.closeUpdateModal(false);
    T.closeWelcome(false);
    T.state.settings.onboarded = savedOnboarded;
    mockApi.check_update = oldCheck;
  }
});

await test('batch subs mode filters no-subtitle items, blocks all-no-subs, and sends has_subtitles payload', async () => {
  calls.length = 0;
  clearToasts();
  T.state.batchOpts = { quality: 'auto', mode: 'video', subs: true, sections: '' };
  T.state.batch = {
    items: [
      { url: 'https://www.bilibili.com/video/BV1subyes0001', status: 'ok', checked: true, error: '', detail: '', token: '',
        data: { url: 'https://www.bilibili.com/video/BV1subyes0001', title: '有字幕', uploader: 'u1', has_subtitles: true, qualities: [{ label: '1080p' }] } },
      { url: 'https://www.bilibili.com/video/BV1subno00002', status: 'ok', checked: true, error: '', detail: '', token: '',
        data: { url: 'https://www.bilibili.com/video/BV1subno00002', title: '无字幕', uploader: 'u2', has_subtitles: false, qualities: [{ label: '1080p' }] } },
    ],
    busy: false, canceled: false, total: 2, truncated: false, grandTotal: 2,
  };
  T.renderBatch(true);

  // Video mode includes has_subtitles boolean on each item payload
  await T.queueBatchDownload();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'start_downloads');
  assert.equal(calls[0][1].length, 2);
  assert.equal(calls[0][1][0].has_subtitles, true);
  assert.equal(calls[0][1][0].subtitles, true);
  assert.equal(calls[0][1][1].has_subtitles, false);
  assert.equal(calls[0][1][1].subtitles, false);

  // Switch to subs mode: partial no-subs shows hint, button reflects eligible count (1), skips no-subs item on download
  calls.length = 0;
  clearToasts();
  el('#batchMode').value = 'subs';
  el('#batchMode').onchange();
  assert.equal(el('#batchSubsHint').classList.contains('hidden'), false);
  assert.match(text(el('#batchSubsHint')), /1 个视频无可用字幕/);
  assert.equal(el('#btnBatchDownload').disabled, false);
  assert.equal(text(el('#btnBatchDownload')), '下载所选 (1)');
  assert.ok(text(el('#batchList')).includes('无可用字幕'));

  clearToasts();
  await T.queueBatchDownload();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][1].length, 1, 'only subtitle-capable item should be sent to start_downloads');
  assert.equal(calls[0][1][0].url, 'https://www.bilibili.com/video/BV1subyes0001');
  assert.equal(calls[0][1][0].has_subtitles, true);
  assert.ok(toastItems().some((t) => t.cls.includes('warn') && t.text.includes('已跳过 1 个无字幕视频')));

  // All selected items have has_subtitles=false: disable button and refuse to call start_downloads
  calls.length = 0;
  clearToasts();
  T.state.batch.items[0].checked = false;
  T.state.batch.items[1].checked = true;
  T.renderBatch();
  assert.equal(el('#btnBatchDownload').disabled, true, 'all-no-subs selection must disable download button');
  assert.match(text(el('#batchSubsHint')), /均无可用字幕/);
  await T.queueBatchDownload();
  assert.equal(calls.length, 0, 'all-no-subs must NOT invoke start_downloads');
  assert.ok(toastItems().some((t) => t.cls.includes('warn') && t.text.includes('均无可用字幕')));
});

await test('global Ctrl+V and #urlInput paste do not clobber drafts/results on non-link text', async () => {
  const oldClipRead = mockApi.clipboard_read;
  const oldExtract = mockApi.extract_batch_links;
  const oldParse = mockApi.parse_url;
  let parseCount = 0;
  try {
    T.switchPage('settings');
    T.setUrlMode('single');
    el('#urlInput').value = '我的草稿输入';
    el('#urlBatch').value = 'https://www.bilibili.com/video/BV1keep000001';
    T.state.result = { ok: true, kind: 'video', url: 'https://www.bilibili.com/video/BV1keep000001', title: '保留结果' };
    el('#resultArea').innerHTML = '<div id="keepSentinel">保留卡</div>';
    clearToasts();

    mockApi.clipboard_read = async () => ({ text: '明天下午三点开会（普通备忘，不是链接）' });
    mockApi.extract_batch_links = async () => ({ ok: false, urls: [], count: 0, total: 0, truncated: false, message: '没有识别到支持的视频链接' });
    mockApi.parse_url = async () => { parseCount++; return { ok: true, kind: 'video', url: 'x', title: 'x', qualities: [] }; };

    await T.handleGlobalPaste();
    assert.equal(T.state.activePage, 'settings', 'non-link global paste must NOT switch page');
    assert.equal(el('#urlInput').value, '我的草稿输入', 'non-link global paste must NOT overwrite #urlInput');
    assert.equal(el('#urlBatch').value, 'https://www.bilibili.com/video/BV1keep000001', 'non-link global paste must NOT overwrite #urlBatch');
    assert.ok(el('#keepSentinel'), 'non-link global paste must NOT clear #resultArea');
    assert.equal(T.state.result.title, '保留结果');
    assert.equal(parseCount, 0, 'non-link global paste must NOT invoke parse_url');
    assert.ok(toastItems().some((t) => t.cls.includes('info') && t.text.includes('未识别到支持的视频链接')));

    // #urlInput paste with two lines of plain text must NOT preventDefault or switch to batch
    const plainPaste = new window.Event('paste', { bubbles: true, cancelable: true });
    plainPaste.clipboardData = { getData: () => '地址：北京市朝阳区\n电话：13800000000' };
    el('#urlInput').dispatchEvent(plainPaste);
    assert.equal(plainPaste.defaultPrevented, false, 'plain multiline paste in #urlInput must use native paste');
    assert.equal(T.state.urlMode, 'single');
    assert.equal(el('#urlBatch').value, 'https://www.bilibili.com/video/BV1keep000001');

    // #urlInput paste with >=2 supported links switches to batch mode
    mockApi.extract_batch_links = async () => ({
      ok: true,
      urls: ['https://www.bilibili.com/video/BV1aa1111111', 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'],
      count: 2, total: 2, truncated: false,
    });
    const multiPaste = new window.Event('paste', { bubbles: true, cancelable: true });
    multiPaste.clipboardData = { getData: () => 'https://www.bilibili.com/video/BV1aa1111111\nhttps://www.youtube.com/watch?v=dQw4w9WgXcQ' };
    el('#urlInput').dispatchEvent(multiPaste);
    assert.equal(multiPaste.defaultPrevented, true, '2+ supported links in #urlInput should switch to batch');
    assert.equal(T.state.urlMode, 'batch');
    await new Promise((r) => setTimeout(r, 30));

    // runBatchFromText clearing #resultArea also resets state.result = null
    T.state.result = { ok: true, kind: 'video', url: 'https://example.test/old', title: 'stale' };
    el('#resultArea').innerHTML = '<div>stale</div>';
    mockApi.extract_batch_links = async () => ({ ok: false, urls: [], count: 0, total: 0, truncated: false, message: '无链接' });
    await T.runBatchFromText('无链接文本');
    assert.equal(T.state.result, null, 'runBatchFromText failure must clear state.result along with DOM');
    assert.equal(el('#resultArea').innerHTML, '');
  } finally {
    mockApi.clipboard_read = oldClipRead;
    mockApi.extract_batch_links = oldExtract;
    mockApi.parse_url = oldParse;
    el('#parseError').classList.add('hidden');
  }
});

await test('showParseError limits unsupported button to drm/unsupported and shows retry for live/notfound/412', async () => {
  const oldParse = mockApi.parse_url;
  let retried = 0;
  try {
    mockApi.parse_url = async () => { retried++; return { ok: true, kind: 'video', url: 'https://example.test/r', title: 'r', qualities: [] }; };
    el('#urlInput').value = 'https://www.bilibili.com/video/BV1retry00001';

    T.showParseError({ error: '直播尚未开始', error_kind: 'live', error_action: 'retry', detail: '' });
    assert.equal(el('#parseError [data-err-action="unsupported"]'), null, 'live must NOT show unsupported button');
    assert.ok(el('#parseError [data-err-action="retry"]'), 'live must show retry button');

    T.showParseError({ error: '资源不存在（404）', error_kind: 'notfound', error_action: 'retry', detail: '' });
    assert.equal(el('#parseError [data-err-action="unsupported"]'), null, 'notfound must NOT show unsupported button');
    const retryBtn = el('#parseError [data-err-action="retry"]');
    assert.ok(retryBtn, 'notfound must show retry button');
    await retryBtn.onclick();
    assert.equal(retried, 1, 'clicking retry must re-invoke doParse');

    T.showParseError({ error: '平台风控拦截（HTTP 412）', error_kind: 'network', error_action: 'retry', detail: '' });
    assert.equal(el('#parseError [data-err-action="unsupported"]'), null);
    assert.ok(el('#parseError [data-err-action="retry"]'));

    T.showParseError({ error: '不支持的站点', error_kind: 'unsupported', error_action: '', detail: '' });
    assert.ok(el('#parseError [data-err-action="unsupported"]'));
  } finally {
    mockApi.parse_url = oldParse;
    el('#parseError').classList.add('hidden');
  }
});

await test('batch error items preserve expandable technical detail and clean misleading copy when empty', async () => {
  const oldExtract = mockApi.extract_batch_links;
  const oldParse = mockApi.parse_url;
  try {
    mockApi.extract_batch_links = async () => ({
      ok: true,
      urls: ['https://example.test/fail-with-detail', 'https://example.test/fail-empty-detail'],
      count: 2, total: 2, truncated: false,
    });
    mockApi.parse_url = async (u) => {
      if (u.includes('with-detail')) {
        return { ok: false, error: '解析/下载失败，请查看下方详情。', detail: 'STDERR <script>evil()</script> HTTP 412' };
      }
      return { ok: false, error: '解析/下载失败，请查看下方详情。', detail: '' };
    };
    await T.runBatchFromText('u1\nu2');
    assert.equal(T.state.batch.items[0].detail, 'STDERR <script>evil()</script> HTTP 412');
    const details = document.querySelectorAll('#batchList .batch-err-detail');
    assert.equal(details.length, 1, 'only error item with non-empty detail renders details element');
    assert.equal(details[0].closest('.pl-sub'), null, 'batch-err-detail must sit outside nowrap .pl-sub');
    assert.equal(details[0].querySelectorAll('script').length, 0, 'detail pre must escape HTML');
    assert.ok(details[0].querySelector('pre').textContent.includes('HTTP 412'));

    // Preserve expanded state across partial renderBatch redraws
    details[0].open = true;
    T.renderBatch();
    assert.equal(el('#batchList .batch-err-detail').open, true);

    // Item without detail must NOT show misleading "请查看下方详情"
    const row2 = document.querySelectorAll('#batchList .pl-row')[1];
    assert.equal(row2.querySelector('.batch-err-detail'), null);
    assert.ok(!row2.textContent.includes('请查看下方详情'), 'empty-detail error must not claim details exist below');
  } finally {
    mockApi.extract_batch_links = oldExtract;
    mockApi.parse_url = oldParse;
  }
});

await test('batch playlist open button sits outside .pl-sub in .pl-row-actions with concise copy', async () => {
  const oldExtract = mockApi.extract_batch_links;
  const oldParse = mockApi.parse_url;
  try {
    mockApi.extract_batch_links = async () => ({ ok: true, urls: ['https://www.bilibili.com/video/BV1list000001'], count: 1, total: 1, truncated: false });
    mockApi.parse_url = async () => ({ ok: true, kind: 'playlist', title: '合集标题', entries: [{ url: 'https://example.test/e1', title: 'e1' }], count: 1, total: 1 });
    await T.runBatchFromText('https://www.bilibili.com/video/BV1list000001');
    const openBtn = el('#batchList [data-batch-open="0"]');
    assert.ok(openBtn, 'playlist row must render 单条打开 button');
    assert.equal(openBtn.closest('.pl-sub'), null, '单条打开 button must NOT be nested inside .pl-sub');
    assert.ok(openBtn.closest('.pl-row-actions'), '单条打开 button must be inside .pl-row-actions');
    const subTxt = text(el('#batchList .pl-sub'));
    assert.equal(subTxt, '合集链接，请用单条解析');
  } finally {
    mockApi.extract_batch_links = oldExtract;
    mockApi.parse_url = oldParse;
  }
});

await test('batch stop button stays disabled as 正在停止… across header redraws', () => {
  T.state.batchOpts = { quality: 'auto', mode: 'video', subs: false, sections: '' };
  T.state.batch = {
    items: [
      { url: 'https://example.test/1', status: 'parsing', data: null, error: '', detail: '', checked: false, token: 't1' },
      { url: 'https://example.test/2', status: 'pending', data: null, error: '', detail: '', checked: false, token: '' },
    ],
    busy: true, canceled: false, total: 2, truncated: false, grandTotal: 2,
  };
  T.renderBatch(true);
  const stopBtn = el('#btnBatchStop');
  assert.ok(stopBtn);
  assert.equal(stopBtn.disabled, false);
  assert.equal(stopBtn.textContent, '停止解析');
  stopBtn.onclick();
  assert.equal(T.state.batch.canceled, true);
  // Simulate another item updating and triggering renderBatch() partial header redraw
  T.state.batch.items[0].status = 'error';
  T.state.batch.items[0].error = '已停止解析';
  T.renderBatch();
  const afterBtn = el('#btnBatchStop');
  assert.ok(afterBtn);
  assert.equal(afterBtn.disabled, true, 'stop button must stay disabled after redraw');
  assert.equal(afterBtn.textContent, '正在停止…', 'stop button must not revert to 停止解析');
});

await test('reset_settings and other write actions show error toast on failure or exception', async () => {
  const oldReset = mockApi.reset_settings;
  const oldClean = mockApi.cleanup_cache;
  const oldExport = mockApi.export_settings;
  const oldImport = mockApi.import_settings;
  try {
    // 1. reset_settings returns ok:false
    clearToasts();
    mockApi.reset_settings = async () => ({ ok: false, message: '保存设置失败，已保留原设置' });
    const clickP = el('#btnResetSettings').onclick();
    T.resolveConfirm(true);
    await clickP;
    assert.ok(toastItems().some((t) => t.cls.includes('err') && t.text.includes('保存设置失败，已保留原设置')));

    // 2. reset_settings throws
    clearToasts();
    mockApi.reset_settings = async () => { throw new Error('disk io error'); };
    const clickP2 = el('#btnResetSettings').onclick();
    T.resolveConfirm(true);
    await clickP2;
    assert.ok(toastItems().some((t) => t.cls.includes('err') && t.text.includes('disk io error')));

    // 3. cleanup_cache fails
    clearToasts();
    mockApi.cleanup_cache = async () => ({ ok: false, message: '更新进行中，暂不能清理更新缓存' });
    await el('#btnCleanCache').onclick();
    assert.ok(toastItems().some((t) => t.cls.includes('err') && t.text.includes('暂不能清理更新缓存')));

    // 4. export_settings fails (not user cancel)
    clearToasts();
    mockApi.export_settings = async () => ({ ok: false, message: '导出失败：Permission denied' });
    await el('#btnExportSettings').onclick();
    assert.ok(toastItems().some((t) => t.cls.includes('err') && t.text.includes('Permission denied')));

    // 5. import_settings throws
    clearToasts();
    mockApi.import_settings = async () => { throw new Error('bad json'); };
    await el('#btnImportSettings').onclick();
    assert.ok(toastItems().some((t) => t.cls.includes('err') && t.text.includes('bad json')));
  } finally {
    mockApi.reset_settings = oldReset;
    mockApi.cleanup_cache = oldClean;
    mockApi.export_settings = oldExport;
    mockApi.import_settings = oldImport;
  }
});

await test('renderJobs preserves <summary> focus across polling re-renders and formats error meta separator', () => {
  T.state.jobFilter = 'all';
  T.state.prevStatus = {};
  T.state.jobs = [
    { id: 'err1', status: 'error', percent: 0, title: 'bad', uploader: 'u', quality_label: 'q', error: '磁盘空间不足。', detail: 'trace-x', error_action: '', stage: '写入磁盘失败', thumbnail: '' },
    { id: 'run1', status: 'running', percent: 25, title: 'run', uploader: 'u', quality_label: 'q', speed: '1 MB/s', eta: '00:10', downloaded: 2, total: 8, thumbnail: '' },
  ];
  T.renderJobs();
  const metaText = text(el('#jobList .job-card.error .job-meta'));
  assert.ok(metaText.includes('磁盘空间不足。 · 写入磁盘失败'), 'job-meta must separate error and stage with ·');
  const sum = el('#jobList .job-card[data-id="err1"] .job-detail > summary');
  assert.ok(sum);
  sum.focus();
  assert.equal(document.activeElement, sum);
  T.state.jobs = [
    { ...T.state.jobs[0] },
    { ...T.state.jobs[1], percent: 55, speed: '2 MB/s' },
  ];
  T.renderJobs();
  assert.equal(document.activeElement.tagName, 'SUMMARY', 'summary focus must survive polling re-render');
  assert.equal(document.activeElement.closest('.job-card').dataset.id, 'err1');
});

await test('reveal_file returning {ok:false} or false shows warn toast', async () => {
  const oldReveal = mockApi.reveal_file;
  try {
    T.state.jobFilter = 'all';
    T.state.jobs = [
      { id: 'done1', status: 'done', percent: 100, title: 'done', uploader: 'u', quality_label: '1080p', filepath: 'C:\\missing\\a.mp4', thumbnail: '' },
    ];
    T.renderJobs();
    const btn = el('#jobList [data-job-action="reveal"]');
    assert.ok(btn);

    clearToasts();
    mockApi.reveal_file = async () => true;
    btn.click();
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(toastItems().length, 0, 'existing file reveal should not emit warn toast');

    clearToasts();
    mockApi.reveal_file = async () => ({ ok: false, opened_dir: true, message: '原文件已不存在或已被移动，已为你打开下载目录' });
    btn.click();
    await new Promise((r) => setTimeout(r, 20));
    assert.ok(toastItems().some((t) => t.cls.includes('warn') && t.text.includes('原文件已不存在或已被移动')));

    clearToasts();
    mockApi.reveal_file = async () => false;
    btn.click();
    await new Promise((r) => setTimeout(r, 20));
    assert.ok(toastItems().some((t) => t.cls.includes('warn') && t.text.includes('已为你打开下载目录')));
  } finally {
    mockApi.reveal_file = oldReveal;
  }
});

await test('CSP removes unsafe-inline from script-src AND style-src, zero inline style=, toast caps at 3, CSS guards', () => {
  const cspMeta = document.querySelector('meta[http-equiv="Content-Security-Policy"]');
  assert.ok(cspMeta);
  const content = cspMeta.getAttribute('content') || '';
  const scriptMatch = content.match(/script-src\s+([^;]+)/i);
  const styleMatch = content.match(/style-src\s+([^;]+)/i);
  assert.ok(scriptMatch, 'CSP must define script-src');
  assert.ok(!scriptMatch[1].includes("'unsafe-inline'"), 'script-src must NOT allow unsafe-inline');
  assert.ok(scriptMatch[1].includes("'self'") && scriptMatch[1].includes('file:'));
  assert.ok(styleMatch, 'CSP must define style-src');
  assert.ok(!styleMatch[1].includes("'unsafe-inline'"), 'style-src must NOT allow unsafe-inline');
  assert.ok(styleMatch[1].includes("'self'") && styleMatch[1].includes('file:'));
  assert.ok(!/\bstyle\s*=/i.test(html), 'web/index.html must contain zero inline style= attributes');
  assert.ok(!/\bstyle\s*=/i.test(js), 'web/app.js must contain zero inline style= attributes');
  assert.ok(!/setAttribute\(\s*['"]style['"]/i.test(js), 'web/app.js must not call setAttribute("style", ...)');

  // Toast concurrency cap: max 3 on screen, oldest removed
  clearToasts();
  for (let i = 1; i <= 10; i++) T.toast(`msg-${i}`, 'info');
  const shown = toastItems();
  assert.equal(shown.length, 3, 'toasts must be capped at 3 simultaneous items');
  assert.deepEqual(shown.map((x) => x.text), ['msg-8', 'msg-9', 'msg-10']);

  // CSS guards: SVG placeholder size, wizardFoot wrap + nowrap link, light text contrast >= 4.5:1
  assert.match(css, /\.job-thumb\s*>\s*svg,\s*\.pl-thumb\s*>\s*svg\s*\{[^}]*width:\s*26px;\s*height:\s*26px;/);
  assert.match(css, /#wizardFoot\s*\{[^}]*flex-wrap:\s*wrap;/);
  assert.match(css, /#wizardFoot\s+\.link-btn\s*\{[^}]*white-space:\s*nowrap;/);

  const lightBlock = css.match(/body\[data-theme="light"\]\s*\{([\s\S]*?)\n\}/);
  assert.ok(lightBlock);
  const readVar = (name) => {
    const m = lightBlock[1].match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`));
    assert.ok(m, `light theme must define --${name}`);
    return m[1];
  };
  const hex2rgb = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
  const srgb = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  const lum = ([r, g, b]) => 0.2126 * srgb(r) + 0.7152 * srgb(g) + 0.0722 * srgb(b);
  const cr = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
  const mix = (fg, bg, a) => fg.map((v, i) => v * a + bg[i] * (1 - a));
  const W = [255, 255, 255];
  assert.ok(cr(hex2rgb(readVar('ok-text')), mix(hex2rgb(readVar('ok')), W, 0.10)) >= 4.5);
  assert.ok(cr(hex2rgb(readVar('warn-text')), mix(hex2rgb(readVar('warn')), W, 0.12)) >= 4.5);
  assert.ok(cr(hex2rgb(readVar('err-text')), mix(hex2rgb('#e8392b'), W, 0.08)) >= 4.5);
  assert.ok(cr(hex2rgb(readVar('accent-text')), mix(hex2rgb(readVar('accent')), W, 0.09)) >= 4.5);
});

await test('R2 UX: danger confirm keeps primary+danger-solid, toasts above modal, #btnPaste multi-link batch, loginState verified, thumb fallback', async () => {
  // UX-P1-1: appConfirm danger button keeps both primary and danger-solid, high-contrast red CSS >= 5.5:1
  const p = T.appConfirm({ title: '删除？', message: '确认删除', okText: '删除账号', danger: true });
  const okBtn = el('#btnConfirmOk');
  assert.ok(okBtn.classList.contains('primary'), 'danger confirm ok button must keep .primary');
  assert.ok(okBtn.classList.contains('danger-solid'), 'danger confirm ok button must have .danger-solid');
  T.resolveConfirm(false);
  await p;
  assert.match(css, /\.btn\.danger-solid,\s*\.btn\.primary\.danger-solid\s*\{[^}]*background:\s*#b42318;[^}]*color:\s*#ffffff;/);

  // UX-P1-2: #toasts z-index above modals (>= 1200)
  const toastZMatch = css.match(/#toasts\s*\{[\s\S]*?z-index:\s*(\d+)/);
  assert.ok(toastZMatch && Number(toastZMatch[1]) >= 1200, '#toasts z-index must be >= 1200 to stay above modals');

  // UX-P2-1: #btnPaste with 2 newline-separated links switches to batch mode instead of concatenating
  const oldNavClip = window.navigator.clipboard;
  const oldExtract = mockApi.extract_batch_links;
  const oldParse = mockApi.parse_url;
  const multiTxt = 'https://www.bilibili.com/video/BV1multi00001\nhttps://www.bilibili.com/video/BV1multi00002';
  Object.defineProperty(window.navigator, 'clipboard', {
    configurable: true,
    value: { readText: async () => multiTxt },
  });
  mockApi.extract_batch_links = async () => ({
    ok: true,
    urls: ['https://www.bilibili.com/video/BV1multi00001', 'https://www.bilibili.com/video/BV1multi00002'],
    count: 2, total: 2, truncated: false,
  });
  mockApi.parse_url = async (u) => ({ ok: true, kind: 'video', url: u, title: 'v', uploader: 'up', qualities: [{ label: '1080p', selector: 'bv*+ba/b', height: 1080 }], has_subtitles: true, extractor: 'BiliBili' });
  try {
    T.bindDownload();
    T.setUrlMode('single');
    el('#urlInput').value = '';
    el('#btnPaste').click();
    await new Promise((r) => setTimeout(r, 40));
    assert.equal(T.state.urlMode, 'batch', '#btnPaste with 2 links must switch to batch mode');
    assert.ok(el('#urlBatch').value.includes('BV1multi00001') && el('#urlBatch').value.includes('BV1multi00002'));
    assert.equal(el('#urlInput').value, '', 'single urlInput must not receive concatenated broken URL');
  } finally {
    Object.defineProperty(window.navigator, 'clipboard', { configurable: true, value: oldNavClip });
    mockApi.extract_batch_links = oldExtract;
    mockApi.parse_url = oldParse;
    T.state.batch = null;
    T.setUrlMode('single');
  }

  // UX-P2-2: loginState reflects online verified status and concise sidebar label
  const oldSettings = { ...T.state.settings };
  const oldLoginInfo = T.state.loginInfo;
  const oldHealth = T.state.health;
  try {
    T.state.settings = { ...oldSettings, cookie_mode: 'file', cookies_file: 'C:\\x\\cookies.txt', login_origin: 'embedded' };
    T.state.loginInfo = { active: true, platforms: { '哔哩哔哩': true } };
    T.state.health = { '哔哩哔哩': { checked: true, valid: true } };
    const lsVerified = T.loginState();
    assert.ok(lsVerified.title.includes('已验证有效') && !lsVerified.title.includes('未在线验证'), 'verified loginState title must not say 未在线验证');
    assert.equal(lsVerified.short, '已验证 · 1 平台');

    T.state.health = {};
    const lsUnverified = T.loginState();
    assert.ok(lsUnverified.title.includes('未在线验证'));
    assert.equal(lsUnverified.short, '已保存 · 1 平台', 'sidebar short label must stay concise to avoid ellipsis');
  } finally {
    T.state.settings = oldSettings;
    T.state.loginInfo = oldLoginInfo;
    T.state.health = oldHealth;
  }

  // UX-P2-3: broken thumbnail <img> error removes img and injects fallback <svg> play icon
  const host = document.createElement('div');
  host.innerHTML = '<div class="pl-thumb"><img src="https://bad.example/a.jpg" data-thumb-err="1" alt=""></div>';
  document.body.appendChild(host);
  try {
    const img = host.querySelector('img');
    img.dispatchEvent(new window.Event('error', { bubbles: false }));
    assert.equal(host.querySelector('img'), null, 'broken img must be removed');
    assert.ok(host.querySelector('.pl-thumb > svg'), 'fallback play svg must be injected after broken img removal');
  } finally {
    host.remove();
  }
});

await test('v1.4.0: retrying job suppresses scary red fail toast until final failure', async () => {
  const oldPoll = mockApi.poll;
  try {
    T.state.jobFilter = 'all';
    T.state.jobQuery = '';
    T.state.jobs = [];
    T.state.jobsJson = '';
    T.state.prevStatus = { rt1: 'running' };
    clearToasts();

    mockApi.poll = async () => ({
      jobs: [{
        id: 'rt1', status: 'error', retrying: true, percent: 0, title: 'retry-vid', uploader: 'up',
        quality_label: '1080p', error: '网络超时', stage: '3 秒后自动重试（第 1 次）', detail: 'timeout',
      }],
    });
    await T.pollOnce();
    assert.equal(toastItems().filter((t) => t.cls.includes('err')).length, 0, 'retrying countdown must NOT pop red error toast');
    const card = el('#jobList .job-card[data-id="rt1"]');
    assert.ok(card && card.classList.contains('retrying'));
    assert.equal(text(card.querySelector('.job-pct')), '重试中');

    // Final failure (retrying: false) SHOULD pop red error toast
    mockApi.poll = async () => ({
      jobs: [{
        id: 'rt1', status: 'error', retrying: false, percent: 0, title: 'retry-vid', uploader: 'up',
        quality_label: '1080p', error: '网络超时', stage: '', detail: 'timeout',
      }],
    });
    await T.pollOnce();
    assert.ok(toastItems().some((t) => t.cls.includes('err') && t.text.includes('下载失败')), 'final error must show error toast');
  } finally {
    mockApi.poll = oldPoll;
  }
});

await test('v1.4.0: incremental renderJobs reuses running card DOM node and #jobSearch filters live', () => {
  T.bindJobTools();
  T.state.jobFilter = 'all';
  T.state.jobQuery = '';
  el('#jobSearch').value = '';
  T.state.jobs = [
    { id: 'inc1', status: 'running', percent: 15, title: 'Alpha Video', uploader: 'Alice', quality_label: '1080p', speed: '2.0 MiB/s', eta: '00:20', downloaded: 1024, total: 10240, stage: '正在下载…', thumbnail: '' },
    { id: 'inc2', status: 'done', percent: 100, title: 'Beta Song', uploader: 'Bob', quality_label: 'MP3', filepath: 'C:\\dl\\beta.mp3', thumbnail: '' },
  ];
  T.renderJobs();
  const cardBefore = el('#jobList .job-card[data-id="inc1"]');
  assert.ok(cardBefore);
  assert.equal(cardBefore.querySelector('.bar-fill').style.width, '15%');

  // High-frequency progress tick: DOM node MUST stay identical (no full innerHTML rebuild)
  T.state.jobs[0] = { ...T.state.jobs[0], percent: 62, speed: '8.5 MiB/s', eta: '00:05', downloaded: 6200 };
  T.renderJobs();
  const cardAfter = el('#jobList .job-card[data-id="inc1"]');
  assert.strictEqual(cardAfter, cardBefore, 'running card DOM node must be reused in-place on progress tick');
  assert.equal(cardAfter.querySelector('.job-pct').textContent, '62%');
  assert.equal(cardAfter.querySelector('.bar-fill').style.width, '62%');
  assert.ok(cardAfter.querySelector('.job-meta').textContent.includes('8.5 MiB/s'));

  // Search box filters jobs instantaneously
  el('#jobSearch').value = 'beta';
  el('#jobSearch').dispatchEvent(new window.Event('input'));
  assert.equal(document.querySelectorAll('#jobList .job-card').length, 1);
  assert.equal(el('#jobList .job-card').dataset.id, 'inc2');

  el('#jobSearch').value = '';
  el('#jobSearch').dispatchEvent(new window.Event('input'));
  assert.equal(document.querySelectorAll('#jobList .job-card').length, 2);
});

await test('v1.4.0: play button calls open_file, copy detail copies text, live job shows stop_live', async () => {
  const oldOpenFile = mockApi.open_file;
  const oldStopLive = mockApi.stop_live_job;
  const oldStartDl = mockApi.start_downloads;
  const oldPoll = mockApi.poll;
  const oldClip = window.navigator.clipboard;
  const openedPaths = [];
  const stoppedLive = [];
  let copiedText = '';
  mockApi.open_file = async (p) => { openedPaths.push(p); return { ok: true }; };
  mockApi.stop_live_job = async (id) => { stoppedLive.push(id); return { ok: true }; };
  mockApi.poll = async () => ({ jobs: T.state.jobs });
  Object.defineProperty(window.navigator, 'clipboard', {
    configurable: true,
    value: { writeText: async (t) => { copiedText = t; } },
  });
  try {
    T.bindDownload();
    T.state.jobFilter = 'all';
    T.state.jobQuery = '';
    T.state.jobs = [
      { id: 'live1', status: 'running', is_live: true, percent: 0, title: '直播间', uploader: '主播', quality_label: '1080p', speed: '1.5 MiB/s', thumbnail: '' },
      { id: 'play1', status: 'done', percent: 100, title: '成片', uploader: 'UP', quality_label: '1080p', filepath: 'C:\\dl\\ok.mp4', thumbnail: '' },
      { id: 'err1', status: 'error', retrying: false, percent: 0, title: '失败任务', uploader: 'UP', quality_label: '1080p', error: '失败', detail: 'ERROR: trace-xyz', thumbnail: '' },
    ];
    T.renderJobs();

    // Live stop button
    const stopBtn = el('#jobList [data-job-action="stop_live"]');
    assert.ok(stopBtn && stopBtn.textContent.includes('停止并保存'));
    stopBtn.click();
    await new Promise((r) => setTimeout(r, 20));
    assert.deepEqual(stoppedLive, ['live1']);

    // Play button
    const playBtn = el('#jobList [data-job-action="play"]');
    assert.ok(playBtn && playBtn.textContent === '播放');
    playBtn.click();
    await new Promise((r) => setTimeout(r, 20));
    assert.deepEqual(openedPaths, ['C:\\dl\\ok.mp4']);

    // Copy detail button inside error job
    const copyBtn = el('#jobList [data-copy-detail]');
    assert.ok(copyBtn);
    copyBtn.click();
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(copiedText, 'ERROR: trace-xyz');

    // Queueing a live video forwards is_live: true
    let queuedItems = null;
    mockApi.start_downloads = async (items) => { queuedItems = items; return { ok: true, ids: ['lv9'] }; };
    T.state.result = {
      ok: true, kind: 'video', url: 'https://live.example/1', title: 'Live', uploader: 'H', thumbnail: '',
      is_live: true, has_subtitles: false, extractor: 'BiliBili',
      qualities: [{ label: '最佳画质', selector: 'bv*+ba/b', height: 1080 }],
    };
    T.state.parseOpts = { qualityIdx: 0, mode: 'video', subs: false, sections: '' };
    await T.queueDownload();
    assert.ok(queuedItems && queuedItems[0].is_live === true);
  } finally {
    mockApi.open_file = oldOpenFile;
    mockApi.stop_live_job = oldStopLive;
    mockApi.start_downloads = oldStartDl;
    mockApi.poll = oldPoll;
    Object.defineProperty(window.navigator, 'clipboard', { configurable: true, value: oldClip });
  }
});

await test('v1.4.0: preferred mode & quality auto-select and detect_system_proxy UI', async () => {
  const qs = [
    { label: '4K', height: 2160, selector: 'q4k' },
    { label: '1080p', height: 1080, selector: 'q1080' },
    { label: '720p', height: 720, selector: 'q720' },
  ];
  assert.equal(T.pickPreferredQualityIdx(qs, 'best'), 0);
  assert.equal(T.pickPreferredQualityIdx(qs, '1080'), 1);
  assert.equal(T.pickPreferredQualityIdx(qs, '1440'), 1, '1440 prefers highest <= 1440 (1080p)');
  assert.equal(T.pickPreferredQualityIdx(qs, '480'), 2, '480 falls back to nearest available (720p)');

  const oldSettings = { ...T.state.settings };
  const oldDetect = mockApi.detect_system_proxy;
  const oldTestProxy = mockApi.test_proxy;
  try {
    T.state.settings = { ...oldSettings, preferred_mode: 'subs', preferred_quality: '720' };
    assert.equal(T.resolvePreferredMode(true), 'subs');
    assert.equal(T.resolvePreferredMode(false), 'video', 'preferred_mode=subs degrades safely to video when no subs');

    mockApi.detect_system_proxy = async () => ({ ok: true, proxy: 'http://127.0.0.1:7897', message: '已检测到系统代理：http://127.0.0.1:7897' });
    mockApi.test_proxy = async () => ({ ok: true, message: '国内可用 42 ms · 海外可用 180 ms' });
    T.bindExtraSettings();
    el('#btnDetectProxy').click();
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(el('#setProxy').value, 'http://127.0.0.1:7897');

    el('#btnTestProxy').click();
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(text(el('#proxyResult')).includes('国内可用 42 ms') && text(el('#proxyResult')).includes('海外可用 180 ms'));
  } finally {
    T.state.settings = oldSettings;
    mockApi.detect_system_proxy = oldDetect;
    mockApi.test_proxy = oldTestProxy;
  }
});

await test('v1.4.0: async env_status refreshes boot versions without blocking', async () => {
  const oldEnvStatus = mockApi.env_status;
  const oldBoot = { ...T.state.boot };
  try {
    T.state.boot.env_probing = true;
    T.state.boot.ytdlp_version = '';
    mockApi.env_status = async () => ({
      ok: true, done: true, ytdlp_ok: true, ytdlp_version: '2026.12.24',
      ffmpeg_ok: true, ffmpeg_version: '7.1', runtimes: [{ name: 'deno', path: 'C:\\deno.exe' }],
    });
    await T.pollEnvStatusAsync();
    assert.equal(T.state.boot.env_probing, false);
    assert.equal(T.state.boot.ytdlp_version, '2026.12.24');
    assert.equal(T.state.boot.ffmpeg_version, '7.1');
  } finally {
    mockApi.env_status = oldEnvStatus;
    T.state.boot = oldBoot;
  }
});

await test('v1.4.0: auto update queues behind open modal, flushes on close, dedups per version & honors skip', async () => {
  const oldCheck = mockApi.check_update;
  const oldSettings = { ...T.state.settings };
  const oldAutoNotified = T.state.autoNotifiedVersion;
  const oldUpdateInfo = T.state.updateInfo;
  try {
    T.state.pendingUpdateModal = null;
    T.state.updatePhase = 'idle';
    T.state.updateChecking = false;
    T.closeUpdateModal(false);
    T.state.settings = { ...oldSettings, auto_check_update: true, update_skipped_version: '', onboarded: false };
    T.state.autoNotifiedVersion = '';
    mockApi.check_update = async () => ({ ok: true, has_update: true, current: '1.3.9', latest: '8.8.8', notes: ['n'] });

    T.openWelcome();
    const stackLen = T.modalStack.length;
    await T.checkAppUpdate(false);
    assert.equal(el('#updateModal').classList.contains('hidden'), true, 'must not stack updateModal over welcomeModal');
    assert.equal(T.modalStack.length, stackLen, 'modalStack must not grow while modal is open');
    assert.ok(T.state.pendingUpdateModal && T.state.pendingUpdateModal.latest === '8.8.8', 'update is queued as pending');

    T.closeWelcome(false);
    await new Promise((r) => setTimeout(r, 430));
    assert.equal(T.state.updModalOpen, true, 'pending updateModal pops after blocking modal closes');
    assert.equal(el('#updateModal').classList.contains('hidden'), false);
    assert.equal(T.state.autoNotifiedVersion, '8.8.8');
    assert.equal(T.state.pendingUpdateModal, null);

    // Closing with "later" then another auto check must NOT nag the same version again in this session.
    T.closeUpdateModal(false);
    await T.checkAppUpdate(false);
    assert.equal(T.state.updModalOpen, false, 'already-notified version must not auto-pop again');
    // Manual check still opens it.
    await T.checkAppUpdate(true);
    assert.equal(T.state.updModalOpen, true, 'manual check still opens modal');

    // Skip version -> never auto pops, and pending entry for skipped version is discarded.
    T.closeUpdateModal(true);
    assert.equal(T.state.settings.update_skipped_version, '8.8.8');
    T.state.pendingUpdateModal = { ok: true, has_update: true, latest: '8.8.8' };
    T.flushPendingUpdateModal();
    assert.equal(T.state.pendingUpdateModal, null, 'skipped pending version is cleared');
    await T.checkAppUpdate(false);
    assert.equal(T.state.updModalOpen, false, 'skipped version must not auto-pop');
  } finally {
    T.state.pendingUpdateModal = null;
    T.closeUpdateModal(false);
    T.closeWelcome(false);
    mockApi.check_update = oldCheck;
    T.state.settings = oldSettings;
    T.state.autoNotifiedVersion = oldAutoNotified;
    T.state.updateInfo = oldUpdateInfo;
  }
});

await test('v1.4.0: pending update is NOT lost if another modal opens during the 350ms flush delay', async () => {
  const oldCheck = mockApi.check_update;
  const oldSettings = { ...T.state.settings };
  const oldAutoNotified = T.state.autoNotifiedVersion;
  try {
    T.state.pendingUpdateModal = null;
    T.state.updatePhase = 'idle';
    T.state.updateChecking = false;
    T.state.settings = { ...oldSettings, auto_check_update: true, update_skipped_version: '' };
    T.state.autoNotifiedVersion = '';
    mockApi.check_update = async () => ({ ok: true, has_update: true, current: '1.3.9', latest: '8.8.7', notes: [] });

    T.openWelcome();
    await T.checkAppUpdate(false);
    assert.ok(T.state.pendingUpdateModal, 'pending queued behind welcome');
    T.closeWelcome(false);
    // Re-open another modal before the 350ms flush timer fires.
    await new Promise((r) => setTimeout(r, 30));
    T.openWelcome();
    await new Promise((r) => setTimeout(r, 400));
    assert.equal(T.state.updModalOpen, false, 'must NOT open over newly opened modal');
    assert.ok(T.state.pendingUpdateModal && T.state.pendingUpdateModal.latest === '8.8.7', 'pending update must be retained');

    T.closeWelcome(false);
    await new Promise((r) => setTimeout(r, 430));
    assert.equal(T.state.updModalOpen, true, 'flush still happens after second modal closes');
    T.closeUpdateModal(false);
  } finally {
    T.state.pendingUpdateModal = null;
    T.closeUpdateModal(false);
    T.closeWelcome(false);
    mockApi.check_update = oldCheck;
    T.state.settings = oldSettings;
    T.state.autoNotifiedVersion = oldAutoNotified;
  }
});

await test('v1.4.0: resume check triggers only after 15min idle and when visible & auto-update enabled', async () => {
  const oldCheck = mockApi.check_update;
  const oldSettings = { ...T.state.settings };
  const oldLast = T.state.lastUpdateCheckAt;
  let vis = 'visible';
  const origVisDesc = Object.getOwnPropertyDescriptor(document, 'visibilityState');
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => vis });
  let checks = 0;
  try {
    T.state.updatePhase = 'idle';
    T.state.updateChecking = false;
    T.state.pendingUpdateModal = null;
    T.state.autoNotifiedVersion = '8.8.9';
    T.state.settings = { ...oldSettings, auto_check_update: true, update_skipped_version: '' };
    mockApi.check_update = async () => { checks++; return { ok: true, has_update: false, current: '1.3.9', latest: '1.3.9' }; };

    T.state.lastUpdateCheckAt = Date.now() - 60 * 1000;
    T.maybeCheckUpdateOnResume();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(checks, 0, 'resume within 15min must NOT trigger an extra check');

    T.state.lastUpdateCheckAt = Date.now() - 16 * 60 * 1000;
    T.maybeCheckUpdateOnResume();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(checks, 1, 'resume after >15min triggers check');

    T.state.lastUpdateCheckAt = Date.now() - 20 * 60 * 1000;
    vis = 'hidden';
    T.maybeCheckUpdateOnResume();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(checks, 1, 'hidden window must NOT trigger resume check');

    vis = 'visible';
    T.state.settings.auto_check_update = false;
    T.maybeCheckUpdateOnResume();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(checks, 1, 'disabled auto_check_update must NOT trigger resume check');
  } finally {
    if (origVisDesc) Object.defineProperty(document, 'visibilityState', origVisDesc);
    else delete document.visibilityState;
    mockApi.check_update = oldCheck;
    T.state.settings = oldSettings;
    T.state.lastUpdateCheckAt = oldLast;
  }
});

await test('v1.4.0: fresh JSDOM never runs boot() twice or clobbers pre-set state.boot via 250ms/ready hooks', async () => {
  const dom2 = new JSDOM(html, { url: 'file:///index.html', runScripts: 'outside-only', pretendToBeVisual: true });
  const w2 = dom2.window;
  try {
    let bootstraps = 0;
    w2.pywebview = {
      api: new Proxy(
        { bootstrap: async () => { bootstraps++; return { settings: { proxy: '' }, platforms: { groups: [] } }; } },
        { get: (t, k) => (k in t ? t[k] : async () => ({ ok: true })) },
      ),
    };
    // Pre-populate state.boot while `booted` closure flag is still false (reproduces CI 250ms collision window).
    w2.eval(js + '\n;state.boot = { settings: { proxy: "http://preset" }, platforms: { groups: [] } }; state.settings = state.boot.settings; window.__s = state;');
    w2.dispatchEvent(new w2.Event('pywebviewready'));
    w2.dispatchEvent(new w2.Event('DOMContentLoaded', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 320));
    assert.equal(bootstraps, 0, 'tryBoot must skip when state.boot is already initialized');
    assert.equal(w2.__s.settings.proxy, 'http://preset', 'pre-set settings must not be overwritten by late boot()');
  } finally {
    w2.close();
  }
});

await test('v1.4.2: download engine & fragments defaults plus TUN mode detection UI', async () => {
  const oldSettings = { ...T.state.settings };
  const oldDetect = mockApi.detect_system_proxy;
  try {
    T.state.settings = { ...oldSettings, fragments: 0, download_engine: '' };
    T.applySettingsToUI();
    assert.equal(el('#setFragments').value, '16', 'missing fragments defaults to 16 concurrency');
    assert.equal(el('#setDownloadEngine').value, 'auto');
    assert.ok(el('#setDownloadEngine').querySelector('option[value="native"]'));
    let savedPatch = null;
    const oldSave = mockApi.save_settings;
    mockApi.save_settings = async (patch) => { savedPatch = patch; return { ok: true, settings: { ...T.state.settings, ...patch } }; };
    T.state.settings.download_engine = 'native';
    T.bindSettings();
    const de = el('#setDownloadEngine');
    de.value = 'auto';
    de.onchange({ target: de });
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(savedPatch && savedPatch.download_engine, 'auto', 'engine select persists setting');
    mockApi.save_settings = oldSave;

    mockApi.detect_system_proxy = async () => ({ ok: true, proxy: '', mode: 'tun', message: '检测到 TUN 透明代理（Mihomo）：无需填写代理' });
    T.bindExtraSettings();
    el('#setProxy').value = '';
    el('#btnDetectProxy').click();
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(text(el('#proxyResult')).includes('TUN 透明代理'));
    assert.equal(el('#setProxy').value, '', 'TUN mode must not require a manual proxy');
  } finally {
    T.state.settings = oldSettings;
    mockApi.detect_system_proxy = oldDetect;
    T.applySettingsToUI();
  }
});

await test('sidebar keeps author and version visible with the automatic proxy explanation in settings', async () => {
  assert.equal(document.querySelector('#setUseSystemProxy'), null, 'proxy auto-follow must be backend policy without checkbox');
  assert.equal(document.querySelector('.proxy-auto-note') !== null, true);
  const cssBase = fs.readFileSync(path.join(ROOT, 'web', 'style.css'), 'utf8');
  assert.ok(cssBase.includes('width: 204px;'), 'sidebar width should be narrowed to 204px');
  const oldBoot = { ...T.state.boot };
  try {
    T.state.boot.app = { name: 'yt-dlp', version: '1.4.3' };
    T.renderSideFoot();
    const foot = el('#sideFoot');
    assert.ok(foot && text(foot).includes('使用引导'));
    assert.ok(text(foot).includes('下载文件夹'));
    assert.equal(text(el('#sideVersion')), 'v1.4.3');
    assert.ok(text(el('.signature')).includes('作者：HELIX'));
    assert.ok(text(el('.proxy-auto-note')).includes('代理'));
  } finally {
    T.state.boot = oldBoot;
  }
});

await test('v1.4.3: login wizard scans local browser logins and can reuse detected account', async () => {
  const oldPlatforms = T.state.boot.platforms;
  const oldBoot = { ...T.state.boot };
  const oldScan = mockApi.browser_login_scan;
  const oldAuto = mockApi.auto_login;
  const oldSave = mockApi.save_settings;
  const oldOpen = mockApi.open_url;
  const scanCalls = [];
  const autoCalls = [];
  const opened = [];
  try {
    T.state.boot = {
      ...T.state.boot,
      app: { name: 'yt-dlp', version: '1.4.3' },
      platforms: { groups: [{ items: [
        { name: 'X（Twitter）', logo: 'x.svg', color: '#111', login_url: 'https://x.com/login', match: ['x'] },
        { name: '哔哩哔哩', logo: 'bilibili.svg', color: '#fb7299', login_url: 'https://passport.bilibili.com/login', match: ['bilibili'] },
      ] }] },
      browser_labels: { edge: 'Edge', chrome: 'Chrome' },
    };
    mockApi.browser_login_scan = async (plat) => {
      scanCalls.push(plat);
      return {
        ok: true,
        detected: [{ platform: 'X（Twitter）', browser: 'edge', browser_name: 'Edge', cookies: 12 }],
        browsers: [{ id: 'edge', name: 'Edge', running: true, status: 'ok', platforms: ['X（Twitter）'] }],
        message: '检测到本机浏览器已登录：Edge · X（Twitter）',
      };
    };
    mockApi.auto_login = async (plat, bid) => {
      autoCalls.push([plat, bid]);
      return {
        ok: true, code: 'ok', browser_name: 'Edge', cookies: 12, platforms: ['X（Twitter）'],
        message: '已从 Edge 读取到登录态 X（Twitter）（12 条 Cookie）',
        settings: { ...T.state.settings, cookie_mode: 'browser', browser: 'edge' },
      };
    };
    mockApi.save_settings = async (patch) => ({ ok: true, settings: { ...T.state.settings, ...patch } });
    mockApi.open_url = async (u) => { opened.push(u); return true; };

    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 30));
    assert.ok(scanCalls.length === 1, 'opening login should scan local browsers');
    assert.ok(text(el('#wizardBody')).includes('检测到本机浏览器已登录账号'));
    assert.ok(text(el('#wizardBody')).includes('Edge · X（Twitter）'));

    el('#wizardBody .wz-plat[data-plat="X（Twitter）"]').click();
    await new Promise((r) => setTimeout(r, 10));
    assert.ok(text(el('#wizardBody')).includes('检测到本机浏览器已登录 X（Twitter）'));
    assert.ok(el('#wzSystem').textContent.includes('用系统浏览器登录'));
    assert.ok(el('#wzEmbedded').textContent.includes('独立登录窗口'));

    const useLocal = el('[data-wz-local="edge"]');
    assert.ok(useLocal, 'detected browser account should have one-click import button');
    useLocal.click();
    await new Promise((r) => setTimeout(r, 30));
    assert.deepEqual(autoCalls[0], ['X（Twitter）', 'edge']);
    assert.ok(text(el('#wizardBody')).includes('登录成功'));
    assert.equal(T.state.settings.browser, 'edge');
  } finally {
    T.closeLoginWizard();
    T.state.boot = oldBoot;
    mockApi.browser_login_scan = oldScan;
    mockApi.auto_login = oldAuto;
    mockApi.save_settings = oldSave;
    mockApi.open_url = oldOpen;
    await new Promise((r) => setTimeout(r, 10));
  }
});

await test('v1.4.3: login choice lets user use system browser with auto-detect for Google OAuth platforms', async () => {
  const oldBoot = { ...T.state.boot };
  const oldScan = mockApi.browser_login_scan;
  const oldOpen = mockApi.open_url;
  const opened = [];
  try {
    T.state.boot = {
      ...T.state.boot,
      platforms: { groups: [{ items: [
        { name: 'X（Twitter）', logo: 'x.svg', color: '#111', login_url: 'https://x.com/login', match: ['x'] },
      ] }] },
    };
    mockApi.browser_login_scan = async () => ({ ok: true, detected: [], browsers: [], message: '未检测到本机浏览器已登录账号' });
    mockApi.open_url = async (u) => { opened.push(u); return true; };
    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 25));
    el('#wizardBody .wz-plat[data-plat="X（Twitter）"]').click();
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(el('#wzSystem').classList.contains('primary'), 'OAuth-prone platform should highlight system browser login');
    el('#wzSystem').click();
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(opened.includes('https://x.com/login'));
    assert.ok(text(el('#wizardBody')).includes('等待你在系统浏览器完成登录'));
    assert.ok(text(el('#wizardBody')).includes('自动'));
  } finally {
    T.closeLoginWizard();
    T.state.boot = oldBoot;
    mockApi.browser_login_scan = oldScan;
    mockApi.open_url = oldOpen;
    await new Promise((r) => setTimeout(r, 10));
  }
});

await test('v1.4.3: targeted local scan preserves other platforms and stale scan results are ignored', async () => {
  const oldBoot = { ...T.state.boot };
  const oldScan = mockApi.browser_login_scan;
  const platforms = [
    { name: 'X（Twitter）', logo: 'x.svg', color: '#111', login_url: 'https://x.com/login', match: ['x'] },
    { name: 'YouTube', logo: 'youtube.svg', color: '#f00', login_url: 'https://accounts.google.com/ServiceLogin', match: ['youtube'] },
  ];
  try {
    T.state.boot = { ...T.state.boot, platforms: { groups: [{ items: platforms }] } };
    const calls = [];
    let resolveTargeted = null;
    mockApi.browser_login_scan = (plat) => {
      calls.push(plat);
      if (!plat) {
        return Promise.resolve({
          ok: true,
          detected: [{ platform: 'YouTube', browser: 'edge', browser_name: 'Edge', cookies: 5 }],
          browsers: [{ id: 'edge', name: 'Edge', running: false, status: 'ok', platforms: ['YouTube'] }],
          message: '检测到本机浏览器已登录：Edge · YouTube',
        });
      }
      if (plat === 'X（Twitter）') {
        return new Promise((resolve) => { resolveTargeted = resolve; });
      }
      return Promise.resolve({ ok: true, detected: [], browsers: [], message: '未检测到' });
    };
    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 30));
    assert.equal(T.WIZ.detected.length, 1);
    assert.equal(T.WIZ.detected[0].platform, 'YouTube');

    T.openLoginChoice('X（Twitter）');
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(resolveTargeted !== null, true, 'targeted scan should start when X has no detected login');
    resolveTargeted({ ok: true, detected: [], browsers: [], message: '未检测到' });
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(T.WIZ.detected.some((d) => d.platform === 'YouTube'), true,
      'targeted scan for X must not wipe YouTube detection');
    assert.equal(T.WIZ.detected.some((d) => d.platform === 'X（Twitter）'), false);

    // A stale scan from a closed/reopened wizard session must not overwrite the newer session.
    let resolveOld = null;
    mockApi.browser_login_scan = () => new Promise((resolve) => { resolveOld = resolve; });
    T.openLoginWizard();
    const oldResolver = resolveOld;
    T.closeLoginWizard();
    T.openLoginWizard();
    // Reopen starts a second pending scan; resolve the first (stale) one with fake detections.
    oldResolver({ ok: true, detected: [{ platform: 'YouTube', browser: 'edge', browser_name: 'Edge', cookies: 9 }], browsers: [], message: '旧结果' });
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(T.WIZ.detected.length, 0, 'stale scan result from previous session must be ignored');
  } finally {
    T.closeLoginWizard();
    T.state.boot = oldBoot;
    mockApi.browser_login_scan = oldScan;
    await new Promise((r) => setTimeout(r, 10));
  }
});

await test('v1.4.3: system browser login captures baseline before opening and polls only_new', async () => {
  const oldBoot = { ...T.state.boot };
  const oldScan = mockApi.browser_login_scan;
  const oldAuto = mockApi.auto_login;
  const oldOpen = mockApi.open_url;
  const oldBaseline = mockApi.browser_login_baseline;
  const oldCancel = mockApi.embedded_login_cancel;
  const calls = [];
  try {
    T.state.boot = {
      ...T.state.boot,
      platforms: { groups: [{ items: [
        { name: 'X（Twitter）', logo: 'x.svg', color: '#111', login_url: 'https://x.com/login', match: ['x'] },
      ] }] },
    };
    mockApi.browser_login_scan = async () => ({ ok: true, detected: [], browsers: [], message: '未检测到' });
    mockApi.browser_login_baseline = async (plat) => { calls.push(['baseline', plat]); return { ok: true }; };
    mockApi.open_url = async (u) => { calls.push(['open', u]); return true; };
    mockApi.embedded_login_cancel = async () => { calls.push(['cancel']); return { ok: true }; };
    mockApi.auto_login = async (plat, bid, onlyNew) => {
      calls.push(['auto', plat, bid, onlyNew]);
      return { ok: false, code: 'decrypt_failed', message: 'Cookie 受系统加密（App-Bound Encryption）保护' };
    };
    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 20));
    T.openLoginChoice('X（Twitter）');
    await new Promise((r) => setTimeout(r, 20));
    el('#wzSystem').click();
    await new Promise((r) => setTimeout(r, 30));
    const iBase = calls.findIndex((c) => c[0] === 'baseline');
    const iOpen = calls.findIndex((c) => c[0] === 'open');
    const iCancel = calls.findIndex((c) => c[0] === 'cancel');
    assert.ok(iBase >= 0 && iOpen > iBase, 'baseline must be captured before opening system browser');
    assert.ok(iCancel >= 0 && iCancel < iBase, 'stale backend login epoch must be canceled before baseline');
    T.WIZ.sysBusy = false;
    await T.systemBrowserPoll();
    await new Promise((r) => setTimeout(r, 15));
    const autoCall = calls.find((c) => c[0] === 'auto');
    assert.deepEqual(autoCall.slice(1), ['X（Twitter）', null, true], 'auto poll must pass only_new=true');
    assert.ok(text(el('#wizardBody')).includes('系统加密'), 'decrypt_failed should stop polling and show honest guidance');
    assert.equal(T.WIZ.step, 'login_choice');
    assert.ok(el('#wzEmbedded').classList.contains('primary'));
    assert.equal(el('#wzReadLocal'), null);
    assert.equal(el('#wzSystem'), null);
    assert.equal(T.WIZ.sysTimer, null);
  } finally {
    T.closeLoginWizard();
    T.state.boot = oldBoot;
    mockApi.browser_login_scan = oldScan;
    mockApi.auto_login = oldAuto;
    mockApi.open_url = oldOpen;
    mockApi.browser_login_baseline = oldBaseline;
    mockApi.embedded_login_cancel = oldCancel;
    await new Promise((r) => setTimeout(r, 15));
  }
});

await test('v1.4.3: back to platform list cancels backend epoch and ignores stale read result', async () => {
  const oldBoot = { ...T.state.boot };
  const oldScan = mockApi.browser_login_scan;
  const oldAuto = mockApi.auto_login;
  const oldCancel = mockApi.embedded_login_cancel;
  let resolveRead = null;
  let cancelCount = 0;
  try {
    T.state.boot = {
      ...T.state.boot,
      platforms: { groups: [{ items: [
        { name: 'X（Twitter）', logo: 'x.svg', color: '#111', login_url: 'https://x.com/login', match: ['x'] },
        { name: '哔哩哔哩', logo: 'bilibili.svg', color: '#f00', login_url: 'https://passport.bilibili.com/login', match: ['bilibili'] },
      ] }] },
    };
    mockApi.browser_login_scan = async () => ({
      ok: true,
      detected: [{ platform: 'X（Twitter）', browser: 'edge', browser_name: 'Edge', cookies: 4 }],
      browsers: [], message: '检测到',
    });
    mockApi.embedded_login_cancel = async () => { cancelCount += 1; return { ok: true }; };
    mockApi.auto_login = () => new Promise((resolve) => { resolveRead = resolve; });
    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 25));
    T.openLoginChoice('X（Twitter）');
    await new Promise((r) => setTimeout(r, 15));
    el('[data-wz-local="edge"]').click();
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(T.WIZ.step, 'reading');
    const beforeBack = cancelCount;
    T.closeLoginWizard();
    await new Promise((r) => setTimeout(r, 15));
    assert.ok(cancelCount > beforeBack, 'closing during read must cancel backend login epoch');
    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 20));
    T.openLoginChoice('哔哩哔哩');
    await new Promise((r) => setTimeout(r, 15));
    resolveRead({ ok: true, message: '旧 X 登录结果', cookies: 4, settings: { cookie_mode: 'browser', browser: 'edge' } });
    await new Promise((r) => setTimeout(r, 25));
    assert.notEqual(T.WIZ.step, 'success', 'stale read result must not turn new platform flow into success');
    assert.ok(!text(el('#wizardBody')).includes('登录成功'));
    assert.equal(T.WIZ.platform && T.WIZ.platform.name, '哔哩哔哩');
  } finally {
    T.closeLoginWizard();
    T.state.boot = oldBoot;
    mockApi.browser_login_scan = oldScan;
    mockApi.auto_login = oldAuto;
    mockApi.embedded_login_cancel = oldCancel;
    await new Promise((r) => setTimeout(r, 10));
  }
});

await test('v1.4.3: system browser guide Back cancels backend epoch and ignores stale poll result', async () => {
  const oldBoot = { ...T.state.boot };
  const oldScan = mockApi.browser_login_scan;
  const oldAuto = mockApi.auto_login;
  const oldBaseline = mockApi.browser_login_baseline;
  const oldCancel = mockApi.embedded_login_cancel;
  const oldOpen = mockApi.open_url;
  let cancelCount = 0;
  let resolvePoll = null;
  try {
    T.state.boot = {
      ...T.state.boot,
      platforms: { groups: [{ items: [
        { name: 'X（Twitter）', logo: 'x.svg', color: '#111', login_url: 'https://x.com/login', match: ['x'] },
        { name: '哔哩哔哩', logo: 'bilibili.svg', color: '#f00', login_url: 'https://passport.bilibili.com/login', match: ['bilibili'] },
      ] }] },
    };
    mockApi.browser_login_scan = async () => ({ ok: true, detected: [], browsers: [], message: '未检测到' });
    mockApi.browser_login_baseline = async () => ({ ok: true });
    mockApi.open_url = async () => true;
    mockApi.embedded_login_cancel = async () => { cancelCount += 1; return { ok: true }; };
    mockApi.auto_login = () => new Promise((resolve) => { resolvePoll = resolve; });
    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 20));
    T.openLoginChoice('哔哩哔哩');
    await new Promise((r) => setTimeout(r, 20));
    el('#wzSystem').click();
    await new Promise((r) => setTimeout(r, 35));
    assert.equal(T.WIZ.step, 'guide');
    T.WIZ.sysBusy = false;
    const pollPromise = T.systemBrowserPoll();
    await new Promise((r) => setTimeout(r, 10));
    const beforeBack = cancelCount;
    el('#wzBack').click();
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(cancelCount > beforeBack, 'guide Back must call embedded_login_cancel to bump backend epoch');
    assert.equal(T.WIZ.step, 'pick');
    resolvePoll({ ok: true, message: '旧登录结果', settings: { cookie_mode: 'browser' } });
    await pollPromise;
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(T.WIZ.step, 'pick', 'stale poll result must not switch back to success');
  } finally {
    T.closeLoginWizard();
    T.state.boot = oldBoot;
    mockApi.browser_login_scan = oldScan;
    mockApi.auto_login = oldAuto;
    mockApi.browser_login_baseline = oldBaseline;
    mockApi.embedded_login_cancel = oldCancel;
    mockApi.open_url = oldOpen;
    await new Promise((r) => setTimeout(r, 15));
  }
});

await test('single share paste submits only the URL and respects partial edits and BV part numbers', async () => {
  const input = el('#urlInput');
  const paste = (value) => {
    const ev = new window.Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(ev, 'clipboardData', { value: { getData: () => value } });
    input.dispatchEvent(ev);
    return ev.defaultPrevented;
  };
  const oldParse = mockApi.parse_url;
  const oldRead = mockApi.clipboard_read;
  const url = 'https://v.douyin.com/abc123/';
  const share = '复制此链接，打开抖音 ' + url + ' 看完整视频';
  try {
    let submitted;
    mockApi.parse_url = async (u) => { submitted = u; return oldParse(); };
    T.setUrlMode('single');
    input.value = '';
    assert.equal(paste(share), true);
    assert.equal(input.value, url);
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.equal(submitted, url);
    mockApi.clipboard_read = async () => ({ text: share });
    input.value = 'draft';
    await el('#btnPaste').onclick();
    assert.equal(input.value, url);
    input.setSelectionRange(1, 3);
    assert.equal(paste(share), false);
    input.select();
    assert.equal(paste(share), true);
    input.value = '';
    assert.equal(paste('BV1234567890?p=2'), false);
    assert.equal(paste(url), false);
    assert.deepEqual(Array.from(T.extractLocalSupportedLinks('BV1234567890?p=2')), ['https://www.bilibili.com/video/BV1234567890?p=2']);
    assert.equal(T.extractLocalSupportedLinks('https://m.bilibili.com/video/BV1234567890?p=2').length, 1);
  } finally {
    mockApi.parse_url = oldParse;
    mockApi.clipboard_read = oldRead;
  }
});

await test('playlist ranges use visible episode numbers across private or missing episodes', async () => {
  const oldParse = mockApi.parse_url;
  const oldStart = mockApi.start_downloads;
  const submitted = [];
  try {
    mockApi.parse_url = async () => ({
      ok: true, kind: 'playlist', title: 'demo', extractor: 'Generic', count: 3, total: 4,
      entries: [1, 3, 4].map((index) => ({ index, url: 'https://example.test/' + index, title: 'E' + index })),
    });
    mockApi.start_downloads = async (items) => { submitted.push(Array.from(items, (it) => it.url)); return { ok: true }; };
    el('#urlInput').value = 'https://example.test/playlist';
    await T.doParse();
    for (const [range, expected] of [['3', [3]], ['2', []], ['4', [4]], ['1 - 3', [1, 3]], ['4-3，1', [1, 3, 4]]]) {
      el('#plRange').value = range;
      el('#btnRangeSel').click();
      assert.equal(el('#btnDownload').disabled, !expected.length);
      const before = submitted.length;
      await T.queueDownload();
      if (expected.length) assert.deepEqual(submitted.at(-1), expected.map((n) => 'https://example.test/' + n));
      else assert.equal(submitted.length, before);
    }
  } finally {
    mockApi.parse_url = oldParse;
    mockApi.start_downloads = oldStart;
  }
});

await test('new batch resets controls and payload together, including hidden sections and live status', async () => {
  const oldSettings = T.state.settings;
  const oldParse = mockApi.parse_url;
  const oldExtract = mockApi.extract_batch_links;
  const oldStart = mockApi.start_downloads;
  try {
    T.state.settings = { ...oldSettings, preferred_mode: 'video', preferred_quality: '720', subtitles: false };
    mockApi.extract_batch_links = async (input) => ({ ok: true, urls: [input + '/1', input + '/2'] });
    mockApi.parse_url = async (url) => ({ ok: true, kind: 'video', title: url, url, is_live: url.endsWith('/1') });
    let sent;
    mockApi.start_downloads = async (items) => { sent = items; return { ok: true }; };
    await T.runBatchFromText('https://example.test/first');
    el('#batchQuality').value = 'h480'; el('#batchQuality').onchange();
    el('#batchSubs').checked = true; el('#batchSubs').onchange();
    el('#batchMode').value = 'audio'; el('#batchMode').onchange();
    el('#batchSection').value = '00:30-01:00'; el('#batchSection').oninput();
    await T.runBatchFromText('https://example.test/second');
    assert.equal(el('#batchMode').value, 'video');
    assert.equal(el('#batchSection').value, '');
    assert.equal(el('#batchQuality').value, 'h720');
    assert.equal(el('#batchSubs').checked, false);
    await T.queueBatchDownload();
    assert.equal(sent.length, 2);
    assert.ok(sent.every((j) => j.mode === 'video' && !j.sections && !j.subtitles && j.selector.includes('720')));
    assert.deepEqual(Array.from(sent, (j) => j.is_live), [true, false]);
  } finally {
    T.state.settings = oldSettings;
    mockApi.parse_url = oldParse;
    mockApi.extract_batch_links = oldExtract;
    mockApi.start_downloads = oldStart;
  }
});

await test('late link extraction cannot replace a newer batch', async () => {
  const oldExtract = mockApi.extract_batch_links;
  try {
    let release;
    mockApi.extract_batch_links = (t) => t === 'first' ? new Promise((r) => { release = r; })
      : Promise.resolve({ ok: true, urls: ['https://example.test/second'] });
    const first = T.runBatchFromText('first');
    await T.runBatchFromText('second');
    release({ ok: true, urls: ['https://example.test/first'] });
    await first;
    assert.equal(T.state.batch.items[0].url, 'https://example.test/second');
  } finally {
    mockApi.extract_batch_links = oldExtract;
  }
});

await test('search scopes bulk actions to eligible visible IDs and empty results disable actions', async () => {
  const oldBulk = mockApi.bulk_job_action;
  const oldPoll = mockApi.poll;
  const search = el('#jobSearch');
  T.bindJobTools();
  const actions = [];
  try {
    mockApi.poll = async () => ({ jobs: T.state.jobs });
    mockApi.bulk_job_action = async (action, ids) => {
      actions.push([action, Array.from(ids)]);
      return { ok: true, count: ids.length };
    };
    T.state.jobFilter = 'all';
    T.state.jobs = [
      { id: '1', title: 'alpha', status: 'done' }, { id: '2', title: 'beta', status: 'done' },
      { id: '3', title: 'alpha', status: 'error', retrying: true },
    ];
    const find = (q) => { search.value = q; search.dispatchEvent(new window.Event('input')); };
    find('alpha');
    assert.equal(el('[data-bulk="clear_failed"]').disabled, true);
    assert.equal(el('[data-bulk="pause_all"]').disabled, false);
    el('[data-bulk="clear_finished"]').click();
    el('[data-bulk="pause_all"]').click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.deepEqual(actions, [['clear_finished', ['1']], ['pause_all', ['3']]]);
    find('no matches');
    assert.ok(Array.from(document.querySelectorAll('[data-bulk]')).every((button) => button.disabled));
    find('');
    el('[data-jfilter="active"]').click();
    assert.equal(el('#jobCount').textContent, '1');
    assert.equal(el('[data-bulk="pause_all"]').disabled, false);
    el('[data-jfilter="all"]').click();
  } finally {
    mockApi.bulk_job_action = oldBulk;
    mockApi.poll = oldPoll;
  }
});

await test('sidecar actions name their real output and avoid claiming an unknown path exists', () => {
  for (const [mode, label, filepath] of [['thumb', '打开封面', 'a.jpg'], ['subs', '打开字幕', 'a.srt']]) {
    const html = T.jobHtml({ id: mode, status: 'done', mode, filepath });
    assert.ok(html.includes(label) && html.includes('data-path="' + filepath + '"'));
  }
  assert.ok(!T.jobHtml({ id: 'old', status: 'done', mode: 'subs' }).includes('文件已生成'));
});

await test('profile switch clears prior account and ignores delayed success and failure', async () => {
  const old = { profiles: mockApi.login_profiles, change: mockApi.switch_profile, health: mockApi.check_login_health };
  const oldInfo = T.state.loginInfo;
  const oldHealth = T.state.health;
  try {
    let active = 'A';
    mockApi.login_profiles = async () => ({ platforms: [{ platform: 'YouTube',
      profiles: ['A', 'B'].map((id) => ({ id, label: id, active: id === active })) }] });
    mockApi.switch_profile = async (_, id) => {
      active = id;
      return { ok: true, overview: { active: true, platforms: { YouTube: 1 } } };
    };
    const success = { ok: true, platforms: { YouTube: { checked: true, valid: true, account: 'Fake A' } } };
    await T.renderLoginProfiles();
    mockApi.check_login_health = async () => success;
    await T.checkLoginHealth();
    assert.match(text(el('#loginHealth')), /Fake A/);
    for (const delayed of [success, { ok: false }]) {
      let release;
      mockApi.check_login_health = () => new Promise((r) => { release = r; });
      const request = T.checkLoginHealth();
      const sel = el('#loginProfiles select');
      sel.value = active === 'A' ? 'B' : 'A';
      await sel.onchange();
      assert.equal(text(el('#loginHealth')), '');
      clearToasts();
      release(delayed);
      await request;
      assert.equal(text(el('#loginHealth')), '');
      assert.equal(T.state.health.YouTube, undefined);
      assert.equal(toastItems().length, 0);
    }
    mockApi.check_login_health = async () => success;
    await T.checkLoginHealth();
    const sel = el('#loginProfiles select');
    sel.value = 'B';
    await sel.onchange();
    assert.equal(text(el('#loginHealth')), '');
  } finally {
    mockApi.login_profiles = old.profiles;
    mockApi.switch_profile = old.change;
    mockApi.check_login_health = old.health;
    T.state.loginInfo = oldInfo;
    T.state.health = oldHealth;
  }
});

await test('out-of-order preference saves preserve newer values, draft and caret', async () => {
  const oldSave = mockApi.save_settings;
  const oldSettings = T.state.settings;
  try {
    T.state.settings = { ...oldSettings, preferred_mode: 'video', preferred_quality: 'best', filename_template: '%(id)s' };
    T.applySettingsToUI();
    const pending = [];
    mockApi.save_settings = (patch) => new Promise((resolve) => {
      const settings = { ...T.state.settings, ...patch };
      pending.push(() => resolve({ ok: true, settings }));
    });
    el('#setPreferredQuality').value = '720';
    const first = el('#setPreferredQuality').onchange();
    el('#setPreferredMode').value = 'audio';
    const second = el('#setPreferredMode').onchange();
    const draft = el('#setFilename');
    draft.focus(); draft.value = 'my new draft'; draft.setSelectionRange(3, 5);
    pending[1](); await second;
    pending[0](); await first;
    assert.equal(draft.value, 'my new draft');
    assert.deepEqual([draft.selectionStart, draft.selectionEnd], [3, 5]);
    assert.equal(T.resolvePreferredMode(true), 'audio');
    assert.equal(el('#setPreferredMode').value, 'audio');
    assert.equal(el('#setPreferredQuality').value, '720');
  } finally {
    mockApi.save_settings = oldSave;
    T.state.settings = oldSettings;
  }
});

await test('same-key writes preserve user order and roll back only to the last confirmed value', async () => {
  const oldSave = mockApi.save_settings;
  const oldSettings = T.state.settings;
  try {
    T.state.settings = { ...oldSettings, preferred_mode: 'video' };
    let unblock;
    const writes = [];
    mockApi.save_settings = (patch) => {
      writes.push(patch.preferred_mode);
      if (writes.length === 1) return new Promise((resolve) => { unblock = resolve; });
      return Promise.resolve({ ok: false, error: 'simulated save failure' });
    };
    const mode = el('#setPreferredMode');
    mode.value = 'audio';
    const first = mode.onchange();
    mode.value = 'thumb';
    const second = mode.onchange();
    assert.deepEqual(writes, ['audio']);
    unblock({ ok: true, settings: { preferred_mode: 'audio' } });
    await Promise.all([first, second]);
    assert.deepEqual(writes, ['audio', 'thumb']);
    assert.equal(mode.value, 'audio');
    assert.equal(T.resolvePreferredMode(true), 'audio');
  } finally {
    mockApi.save_settings = oldSave;
    T.state.settings = oldSettings;
  }
});

await test('Ctrl+Q explicitly offers exit and counts pending retries without quitting immediately', async () => {
  const previous = mockApi.close_action;
  const jobs = T.state.jobs;
  const calls = [];
  try {
    mockApi.close_action = async (action) => { calls.push(action); return { ok: true }; };
    for (const active of [false, true]) {
      T.state.jobs = active ? [{ status: 'error', retrying: true }] : [];
      el('#btnHelp').focus();
      document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'q', ctrlKey: true, bubbles: true, cancelable: true }));
      assert.equal(T.getTopModal(), el('#closeModal'));
      assert.equal(el('#btnCloseQuit').textContent, active ? '暂停并退出' : '退出程序');
      assert.equal(calls.length, 0);
      if (active) await el('#btnCloseQuit').onclick();
      else el('#btnCloseCancel').click();
    }
    assert.deepEqual(calls, ['quit']);
  } finally {
    T.closeCloseModal();
    mockApi.close_action = previous;
    T.state.jobs = jobs;
  }
});

await test('WeChat uses normal Parse and Enter, loads a private preview, and never submits just from paste or batch', async () => {
  const oldParse = mockApi.parse_url, oldStart = mockApi.start_downloads, oldExtract = mockApi.extract_batch_links;
  const oldPreview = mockApi.channel_preview;
  const share = 'https://weixin.qq.com/sph/Demo123';
  const input = el('#urlInput');
  const requests = [];
  const submitted = [];
  try {
    T.setUrlMode('single');
    mockApi.parse_url = async (...args) => {
      requests.push(args);
      if (!args[3]) return { ok: false, confirm_channel: true, error: '需确认' };
      return { ok: true, kind: 'video', url: share, title: '渠道测试', media_id: 'Demo123', extractor: '微信视频号',
        channel_ref: 'local-id', has_thumbnail: false, has_subtitles: false, qualities: [
          { selector: 'b', channel_codec: 'h264', label: 'H.264 · MP4' },
          { selector: 'b', channel_codec: 'h265', label: 'H.265 · MP4' }] };
    };
    mockApi.start_downloads = async (items) => { submitted.push(items); return { ok: true, ids: ['test'] }; };
    mockApi.channel_preview = async (ref) => ref === 'local-id' ? 'data:image/jpeg;base64,/9j/AA==' : '';
    input.value = share + '?tracking=private';
    input.dispatchEvent(new window.Event('input'));
    assert.equal(el('#channelNotice'), null);
    assert.equal(text(el('#btnParse')), '解析');
    assert.doesNotMatch(text(el('.url-card')), /MTO|mtotech|腾讯元宝/);
    await T.doParse();
    assert.equal(requests.length, 0);
    await el('#btnParse').onclick();
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(requests.length, 1);
    assert.equal(requests[0][0], share);
    assert.equal(requests[0][3], share);
    assert.ok(!JSON.stringify(requests).includes('tracking'));
    assert.match(text(el('#resultArea')), /渠道测试/);
    assert.doesNotMatch(text(el('#resultArea')), /MTO|腾讯提供|确认解析/);
    assert.equal(el('#videoCard .thumb-wrap img').getAttribute('src'), 'data:image/jpeg;base64,/9j/AA==');
    assert.equal(el('#modeSeg [data-mode=thumb]').disabled, true);
    await T.queueDownload();
    assert.equal(submitted[0][0].channel_ref, 'local-id');
    assert.equal(submitted[0][0].channel_codec, 'h264');
    assert.equal(requests.length, 1);
    input.value = share + '2';
    await el('#btnParse').onclick();
    assert.equal(requests.length, 1, 'a changed link cannot reuse an old button confirmation');
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', repeat: true }));
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', isComposing: true }));
    assert.equal(requests.length, 1);
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter' }));
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(requests.length, 2);
    assert.equal(requests[1][3], share + '2');
    mockApi.extract_batch_links = async () => ({ ok: true, urls: [share] });
    await T.runBatchFromText(share);
    assert.equal(requests.filter((args) => args[3]).length, 2);
    assert.ok(el('[data-batch-open]'));
    el('[data-batch-open]').click();
    assert.equal(requests.filter((args) => args[3]).length, 2);
    assert.equal(input.value, share);
    assert.equal(text(el('#btnParse')), '解析');
  } finally {
    input.value = ''; input.dispatchEvent(new window.Event('input'));
    mockApi.parse_url = oldParse; mockApi.start_downloads = oldStart; mockApi.extract_batch_links = oldExtract;
    mockApi.channel_preview = oldPreview;
  }
});

await test('slow preview cannot paint on a different result and an invalid image cannot block download', async () => {
  const oldParse = mockApi.parse_url, oldPreview = mockApi.channel_preview;
  const input = el('#urlInput');
  let release;
  try {
    mockApi.parse_url = async (url) => ({ ok: true, url, kind: 'video', title: url, channel_ref: url, qualities: [] });
    mockApi.channel_preview = () => new Promise((r) => { release = r; });
    input.value = 'https://weixin.qq.com/sph/TestA'; input.dispatchEvent(new window.Event('input'));
    await el('#btnParse').onclick();
    mockApi.channel_preview = async () => 'data:image/svg+xml,<svg onload="alert(1)"/>';
    input.value = 'https://weixin.qq.com/sph/TestB'; input.dispatchEvent(new window.Event('input'));
    await el('#btnParse').onclick();
    release('data:image/jpeg;base64,/9j/AA==');
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(el('#videoCard .thumb-wrap img'), null);
    assert.equal(el('#btnDownload').disabled, false);
  } finally {
    input.value = ''; input.dispatchEvent(new window.Event('input'));
    mockApi.parse_url = oldParse; mockApi.channel_preview = oldPreview;
  }
});

await test('protected browser scan guides to one usable embedded login path, without closing the browser', async () => {
  const oldBoot = T.state.boot, oldScan = mockApi.browser_login_scan;
  const oldStart = mockApi.embedded_login_start, oldRead = mockApi.auto_login;
  let scans = 0, started = 0;
  try {
    T.state.boot = { ...oldBoot, platforms: { groups: [{items: [
      { name: '哔哩哔哩', login_url: 'https://example.test/login' }
    ]}] } };
    mockApi.browser_login_scan = async () => {
      scans++;
      return { ok: true, detected: [], browsers: [
        { name: 'Edge', status: 'decrypt_failed' }, { name: 'Chrome', status: 'decrypt_failed' }
      ], message: 'App-Bound Encryption' };
    };
    mockApi.embedded_login_start = async (platform) => {
      assert.equal(platform, '哔哩哔哩'); started++; return { ok: false, message: '模拟独立窗口未打开' };
    };
    mockApi.auto_login = async () => { throw Error('should not read browser again'); };
    T.openLoginWizard();
    await new Promise((r) => setTimeout(r, 10));
    assert.match(text(el('#wizardBody .wz-recovery ol')), /下方选择.*应用内登录/);
    assert.equal(el('#wizardBody .wz-recovery details').open, false);
    assert.equal(el('#wzBrowserLink'), null);
    el('[data-plat="哔哩哔哩"]').click();
    assert.equal(scans, 1);
    assert.equal(text(el('#wzEmbedded')), '应用内登录');
    assert.ok(el('#wzEmbedded').classList.contains('primary'));
    assert.equal(el('#wzSystem'), null);
    assert.equal(el('#wzReadLocal'), null);
    assert.match(text(el('#wizardBody .wz-recovery ol')), /立即读取/);
    el('#wzEmbedded').click();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(started, 1);
    assert.ok(el('#wzReopen'));
    assert.ok(el('#wzManualLink'));
    assert.equal(el('#wzSystem'), null);
    assert.match(text(el('#wizardBody')), /先不要关闭/);
  } finally {
    T.closeLoginWizard(); T.state.boot = oldBoot; mockApi.browser_login_scan = oldScan;
    mockApi.embedded_login_start = oldStart; mockApi.auto_login = oldRead;
  }
});

await test('multiple cuts and selected chapters have independent targets and honor output preferences', async () => {
  const oldParse = mockApi.parse_url, oldStart = mockApi.start_downloads;
  const sent = [];
  try {
    mockApi.parse_url = async (url) => ({ ok: true, kind: 'video', title: '本地', media_id: 'm', url,
      qualities: [{ label: 'HD', selector: '137+140', height: 1080 }], chapters: [
        { title: 'intro', index: 1, sections: '00:00:00-00:00:02.375' },
        { title: '<img>second', index: 2, sections: '00:00:02.375-00:00:05' }] });
    mockApi.start_downloads = async (items) => { sent.push(items); return { ok: true, ids: items.map((i) => i.url) }; };
    el('#urlInput').value = 'https://example.test/video';
    await T.doParse();
    el('#sectionInput').value = '00:01-00:03，00:04-00:05,00:01-00:03';
    el('#sectionInput').oninput();
    el('#editing').click();
    await T.queueDownload();
    assert.deepEqual(Array.from(sent[0], (i) => i.sections), ['00:01-00:03', '00:04-00:05']);
    assert.ok(sent[0].every((i) => i.skip_existing && i.editing && i.height === 1080 && i.media_id === 'm'));
    el('#sectionInput').value = '00:01-00:03,00:04-00:02';
    el('#sectionInput').oninput();
    await T.queueDownload();
    assert.equal(sent.length, 1);
    el('#byChapter').click();
    assert.equal(el('#chapterPanel img'), null);
    assert.ok(el('#sectionGroup').classList.contains('hidden'));
    el('#chapterNone').click();
    assert.ok(el('#btnDownload').disabled);
    el('[data-chapter="1"]').click();
    el('#skipExisting').click();
    el('#modeSeg [data-mode="audio"]').click();
    await T.queueDownload();
    assert.equal(sent[1].length, 1);
    assert.equal(sent[1][0].sections, '00:00:02.375-00:00:05');
    assert.equal(sent[1][0].editing, false);
    assert.equal(sent[1][0].skip_existing, false);
    assert.match(sent[1][0].chapter, /second/);
  } finally { mockApi.parse_url = oldParse; mockApi.start_downloads = oldStart; }
});

await test('range outside first 100 episodes loads actual later items, preserves choices and only queues new range', async () => {
  const oldParse = mockApi.parse_url, oldStart = mockApi.start_downloads;
  let sent;
  try {
    mockApi.parse_url = async (url, token, range) => {
      const indices = range ? [101, 102, 103] : [1, 2];
      if (range) assert.equal(range, '101-103');
      return { ok: true, kind: 'playlist', title: 'Collection', count: indices.length, total: 130, more: true, range: !!range, url,
        entries: indices.map((index) => ({ index, url: 'https://example.test/' + index, title: 'Episode ' + index })) };
    };
    mockApi.start_downloads = async (items) => { sent = items; return { ok: true }; };
    el('#urlInput').value = 'https://example.test/list';
    await T.doParse();
    el('#editing').click();
    el('#plRange').value = '101-103';
    await el('#btnRangeSel').onclick();
    assert.equal(el('#editing').checked, true);
    await T.queueDownload();
    assert.deepEqual(Array.from(sent, (i) => i.url.split('/').at(-1)), ['101', '102', '103']);
    await el('#plFirst').onclick();
    assert.equal(el('.pl-idx').textContent, '1');
  } finally { mockApi.parse_url = oldParse; mockApi.start_downloads = oldStart; }
});

await test('schedule stays in the current desktop, rejects past times and renders the reservation', async () => {
  const oldStart = mockApi.start_downloads;
  const scheduled = [];
  try {
    mockApi.start_downloads = async (items) => { scheduled.push(items[0]); return { ok: true, ids: ['1'] }; };
    el('#urlInput').value = 'https://example.test/live';
    el('#btnSchedule').click();
    el('#liveAt').value = '2020-01-01T10:15';
    await el('#btnScheduleGo').onclick();
    assert.equal(scheduled.length, 0);
    el('#liveAt').value = '2035-02-01T11:30';
    await el('#btnScheduleGo').onclick();
    assert.equal(scheduled.length, 1);
    assert.ok(scheduled[0].wait_live && scheduled[0].is_live);
    assert.equal(scheduled[0].scheduled_at, new Date('2035-02-01T11:30').getTime() / 1000);
    assert.match(T.jobHtml({ ...scheduled[0], status: 'queued', id: 'one', stage: '预约录制 · 02-01 11:30' }), /已预约/);
  } finally { mockApi.start_downloads = oldStart; }
});

await test('stale single, batch and poll responses cannot replace newer user choices', async () => {
  const old = { ...mockApi };
  const input = el('#urlInput');
  const edit = (url) => { input.value = url; input.dispatchEvent(new window.Event('input')); };
  const a = 'https://example.test/slow', b = 'https://example.test/new';
  const video = (url) => ({ ok: true, kind: 'video', title: url, url, qualities: [] });
  try {
    T.setUrlMode('single');
    let release, submitted;
    mockApi.parse_url = (url) => url === a ? new Promise((r) => { release = r; }) : Promise.resolve(video(url));
    mockApi.start_downloads = async (items) => { submitted = items[0].url; return { ok: true, ids: ['1'] }; };
    edit(a);
    const first = T.doParse();
    edit(b);
    await T.doParse();
    release(video(a));
    await first;
    await T.queueDownload();
    assert.equal(submitted, b);
    edit(a);
    assert.equal(el('#btnDownload'), null);
    mockApi.extract_batch_links = () => new Promise((r) => { release = r; });
    const batch = T.runBatchFromText(a);
    edit(b);
    await T.doParse();
    release({ ok: true, urls: [a] });
    await batch;
    assert.equal(T.state.result.url, b);
    mockApi.poll = () => new Promise((r) => { release = r; });
    const oldPoll = T.pollOnce();
    mockApi.poll = async () => ({ jobs: [{ id: '1', status: 'done' }] });
    await T.pollOnce();
    release({ jobs: [{ id: '1', status: 'running' }] });
    await oldPoll;
    assert.equal(T.state.jobs[0].status, 'done');
  } finally { Object.assign(mockApi, old); }
});

await test('failed or stale range requests cannot submit the previous page of 100 episodes', async () => {
  const oldParse = mockApi.parse_url, oldStart = mockApi.start_downloads;
  const page = (first, n) => ({ ok: true, kind: 'playlist', title: 'series', total: 400, count: n,
    url: 'https://example.test/list', entries: Array.from({ length: n }, (_, i) => ({
      index: first + i, title: String(first + i), url: 'https://example.test/' + (first + i) })) });
  const edit = (text) => { el('#plRange').value = text; el('#plRange').dispatchEvent(new window.Event('input')); };
  try {
    let release, submissions = 0;
    mockApi.parse_url = async () => page(1, 100);
    mockApi.start_downloads = () => { submissions++; return new Promise((r) => { release = r; }); };
    el('#urlInput').value = 'https://example.test/list';
    await T.doParse();
    const pending = T.queueDownload();
    edit('101-103');
    release({ ok: true, ids: ['1'] });
    await pending;
    assert.equal(el('#btnDownload').disabled, true);
    mockApi.parse_url = async () => { throw Error('bridge'); };
    await el('#btnRangeSel').onclick();
    assert.ok(el('#btnDownload').disabled);
    await T.queueDownload();
    assert.equal(submissions, 1);
    mockApi.parse_url = () => new Promise((r) => { release = r; });
    const first = el('#btnRangeSel').onclick();
    edit('251-252');
    mockApi.parse_url = async () => page(251, 2);
    await el('#btnRangeSel').onclick();
    release(page(101, 3));
    await first;
    assert.deepEqual(Array.from(T.state.result.entries, (e) => e.index), [251, 252]);
    assert.equal(el('#btnDownload').disabled, false);
  } finally { mockApi.parse_url = oldParse; mockApi.start_downloads = oldStart; }
});

await test('bulk resume waits for all pause signals and the refreshed list', async () => {
  const oldBulk = mockApi.bulk_job_action, oldPoll = mockApi.poll;
  try {
    T.state.jobFilter = 'all'; T.state.jobQuery = '';
    const paused = { id: 'a', status: 'paused' };
    const running = { id: 'b', status: 'running' };
    T.state.jobs = [paused, running];
    T.renderJobs();
    const resume = el('[data-bulk="resume_all"]');
    let release;
    mockApi.bulk_job_action = () => new Promise((r) => { release = r; });
    mockApi.poll = async () => ({ jobs: [paused, { ...running, pausing: true }] });
    el('[data-bulk="pause_all"]').click();
    assert.equal(resume.disabled, true);
    release({ ok: true, count: 1 });
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(resume.disabled, true);
    mockApi.poll = async () => ({ jobs: [paused, { ...running, status: 'paused' }] });
    await T.pollOnce();
    assert.equal(resume.disabled, false);
  } finally { mockApi.bulk_job_action = oldBulk; mockApi.poll = oldPoll; }
});

const settleUI = () => new Promise((resolve) => setImmediate(resolve));
function pendingReply() {
  let finish;
  const promise = new Promise((resolve) => { finish = resolve; });
  return { promise, finish };
}

async function withLoginPage(run) {
  const w = new JSDOM(html, { runScripts: 'outside-only', url: 'file:///index.html', pretendToBeVisual: true }).window;
  const api = {
    browser_login_scan: async () => ({ ok: true, detected: [], browsers: [] }),
    embedded_login_start: async () => ({ ok: true }), embedded_login_cancel: async () => ({ ok: true }),
    embedded_login_poll: async () => ({ open: true, result: null }),
    login_profiles: async () => ({ platforms: [] }), login_overview: async () => ({ active: false }),
  };
  w.pywebview = { api };
  w.eval(js + '\n;window.testLogin={state,WIZ,openLoginWizard,closeLoginWizard,openLoginChoice,startEmbeddedLogin,pollEmbedded,bindWizard,polling:()=>!!embTimer};');
  const ui = w.testLogin;
  const items = ['哔哩哔哩', '抖音'].map((name) => ({ name, login_url: 'https://example.test/login' }));
  ui.state.boot = { platforms: { groups: [{ items }] }, extractors: { working: 1 } };
  ui.bindWizard();
  try { await run(ui, api, (sel) => w.document.querySelector(sel)); }
  finally { ui.closeLoginWizard(); w.close(); }
}

await test('one detected account uses its exact platform and browser, multiple results require a choice', () =>
  withLoginPage(async (ui, api, get) => {
    const found = { browser: 'edge', browser_name: 'Edge', platform: '哔哩哔哩' };
    const calls = [];
    api.browser_login_scan = async () => ({ ok: true, detected: [found] });
    api.auto_login = async (...args) => { calls.push(args); return { ok: true }; };
    ui.openLoginWizard(); await settleUI();
    get('#wzUseFirstDetected').click(); await settleUI();
    assert.deepEqual(calls, [['哔哩哔哩', 'edge']]);
    assert.equal(ui.WIZ.step, 'success');
    ui.closeLoginWizard();
    api.browser_login_scan = async () => ({ ok: true, detected: [found, { ...found, platform: '抖音' }] });
    ui.openLoginWizard(); await settleUI();
    assert.equal(get('#wzUseFirstDetected'), null);
    get('[data-plat="抖音"]').click();
    get('[data-wz-local="edge"]').click(); await settleUI();
    assert.deepEqual(calls[1], ['抖音', 'edge']);
  }));

await test('a late global browser scan cannot replace a newer platform selection', () =>
  withLoginPage(async (ui, api, get) => {
    const older = pendingReply();
    const detected = (platform, browser) => ({ platform, browser, browser_name: browser });
    api.browser_login_scan = (name) => name ? Promise.resolve({ ok: true, detected: [detected(name, 'edge')] }) : older.promise;
    ui.openLoginWizard(); ui.openLoginChoice('抖音'); await settleUI();
    older.finish({ ok: true, detected: [detected('抖音', 'chrome'), detected('哔哩哔哩', 'chrome')] });
    await settleUI();
    assert.deepEqual(Array.from(ui.WIZ.detected, (d) => d.platform + d.browser).sort(), ['哔哩哔哩chrome', '抖音edge'].sort());
    assert.ok(get('[data-wz-local="edge"]'));
  }));

await test('reopening login during a pending poll leaves the new timer running and recovers from a closed session', () =>
  withLoginPage(async (ui, api, get) => {
    const old = pendingReply();
    let calls = 0;
    api.embedded_login_poll = async () => ++calls === 1 ? old.promise : { open: true };
    ui.openLoginWizard('哔哩哔哩'); await settleUI();
    await ui.startEmbeddedLogin('哔哩哔哩');
    await ui.startEmbeddedLogin('哔哩哔哩');
    old.finish({ open: false, result: { ok: false, code: 'canceled' } }); await settleUI();
    assert.equal(calls, 2);
    assert.ok(ui.polling());
    api.embedded_login_poll = async () => ({ open: false, result: null, waiting: false });
    await ui.pollEmbedded();
    assert.ok(!ui.polling() && get('#wzReopen'));
  }));

await test('read is disabled during startup and a stale launch response cannot cancel a new login', () =>
  withLoginPage(async (ui, api, get) => {
    const slow = pendingReply();
    let cancellations = 0;
    api.embedded_login_cancel = async () => { cancellations++; return { ok: true }; };
    api.embedded_login_start = async (name) => name === '哔哩哔哩' ? slow.promise : { ok: true };
    ui.openLoginWizard('哔哩哔哩'); await settleUI();
    const first = ui.startEmbeddedLogin('哔哩哔哩');
    assert.equal(get('#wzRead').disabled, true);
    ui.closeLoginWizard(); ui.openLoginWizard('抖音'); await settleUI();
    await ui.startEmbeddedLogin('抖音');
    const before = cancellations;
    slow.finish({ ok: true }); await first; await settleUI();
    assert.equal(cancellations, before);
    assert.equal(ui.WIZ.platform.name, '抖音');
    assert.equal(get('#wzRead').disabled, false);
    assert.ok(ui.polling());
  }));

await test('canceling an import during validation prevents stale settings and false success on another platform', () =>
  withLoginPage(async (ui, api, get) => {
    const validation = pendingReply();
    let saves = 0;
    api.choose_cookies_file = async () => 'test-only.txt';
    api.validate_cookies_file = async () => validation.promise;
    api.save_settings = async () => { saves++; return { ok: true, settings: {} }; };
    ui.openLoginWizard('哔哩哔哩'); await settleUI();
    get('#wzManualLink').click(); await settleUI();
    get('#wzChooseFile').click(); await settleUI();
    ui.closeLoginWizard(); ui.openLoginWizard('抖音');
    validation.finish({ ok: true, count: 1 }); await settleUI();
    assert.equal(saves, 0);
    assert.equal(ui.WIZ.step, 'login_choice');
    assert.equal(ui.WIZ.platform.name, '抖音');
  }));

await test('preview-only retry uses the original reference and never submits the share again', async () => {
  const parse = mockApi.parse_url, preview = mockApi.channel_preview;
  const input = el('#urlInput');
  let resolves = 0, images = 0;
  const next = pendingReply();
  try {
    mockApi.parse_url = async (url) => {
      resolves++;
      return { ok: true, url, kind: 'video', title: 'Demo', channel_ref: 'test-ref', qualities: [] };
    };
    mockApi.channel_preview = async (ref) => {
      assert.equal(ref, 'test-ref');
      return ++images === 1 ? '' : next.promise;
    };
    T.setUrlMode('single');
    input.value = 'https://weixin.qq.com/sph/DemoPreview'; input.dispatchEvent(new window.Event('input'));
    await el('#btnParse').onclick(); await settleUI();
    const button = el('#videoCard .thumb-wrap button');
    assert.equal(button.textContent, '重试预览');
    button.click(); button.click();
    assert.ok(button.disabled && !el('#btnDownload').disabled);
    next.finish('data:image/jpeg;base64,/9j/AA=='); await settleUI();
    const image = el('#videoCard .thumb-wrap img');
    assert.ok(image);
    image.dispatchEvent(new window.Event('load'));
    assert.equal(el('#videoCard .thumb-wrap').hasAttribute('aria-busy'), false);
    assert.deepEqual([resolves, images], [1, 2]);
  } finally {
    input.value = ''; input.dispatchEvent(new window.Event('input'));
    mockApi.parse_url = parse; mockApi.channel_preview = preview;
  }
});

await test('XHS single and batch downloads use their own resolved sources and provide recovery actions', async () => {
  const old = { ...mockApi };
  const input = el('#urlInput');
  const url = 'https://xhslink.com/o/one';
  let sent;
  try {
    T.setUrlMode('single');
    mockApi.parse_url = async (u) => ({ ok: true, kind: 'video', url: u, title: 'XHS', media_id: 'a'.repeat(24), note_ref: 'ref-' + u });
    mockApi.start_downloads = async (items) => { sent = items; return { ok: true }; };
    input.value = url; input.dispatchEvent(new window.Event('input'));
    await T.doParse();
    await T.queueDownload();
    assert.equal(sent[0].note_ref, 'ref-' + url);
    mockApi.extract_batch_links = async () => ({ ok: true, urls: [url, url + '2'] });
    await T.runBatchFromText(url);
    await T.queueBatchDownload();
    assert.deepEqual(Array.from(sent, (it) => it.note_ref), ['ref-' + url, 'ref-' + url + '2']);
    const err = { error: '请复制完整链接', error_action: 'xhs', error_kind: 'format' };
    T.showParseError(err);
    assert.equal(el('#btnErrLogin').textContent, '登录小红书');
    input.value = url;
    el('[data-err-action="replace-link"]').click();
    assert.equal(input.selectionEnd - input.selectionStart, url.length);
    assert.match(T.jobHtml({ ...err, status: 'error', id: 'one' }), /重贴链接/);
  } finally { Object.assign(mockApi, old); }
});

await test('board shows every job once, preserves detail and tracks actual aggregate speed while filtering', () => {
  const saved = { ...T.state };
  try {
    T.bindJobTools();
    Object.assign(T.state, { jobView: 'board', jobFilter: 'all', jobQuery: '', totalSpeeds: [1, 2, 3], jobs: [
      { id: 'f', title: '失败', status: 'error', detail: 'failed' },
      { id: 'd', title: '完成', status: 'done' },
      { id: 'r', title: '运行', status: 'running', speed: '1.5 MiB/s' },
      { id: 'a', title: '音频', status: 'running', speed: '512 KiB/s' },
      { id: 'w', title: '等待', status: 'error', retrying: true },
      { id: 'x', title: '取消', status: 'canceled' },
    ] });
    T.renderJobs();
    const ids = (group) => Array.from(document.querySelectorAll(`[data-lane="${group}"] .job-card`), c => c.dataset.id);
    assert.deepEqual(ids('active'), ['r', 'a', 'w']);
    assert.deepEqual(ids('done'), ['d']);
    assert.deepEqual(ids('failed'), ['f', 'x']);
    assert.equal(text(el('#speedValue')), '2.0');
    assert.equal(text(el('#speedUnit')), 'MB/s');
    assert.equal(text(el('[data-jfilter="failed"] .nav-side')), '1');
    const card = el('.job-card.running');
    T.state.jobs[2].percent = 71;
    T.renderJobs();
    assert.equal(el('.job-card.running'), card);
    assert.equal(text(card.querySelector('.job-pct')), '71%');
    el('#jobList .job-detail').open = true;
    el('[data-view="list"]').click();
    assert.equal(el('#jobList .job-detail').open, true);
    assert.equal(document.querySelectorAll('#jobList > .job-card').length, 6);
    el('[data-jfilter="failed"]').click();
    assert.equal(el('#jobList .job-card').dataset.id, 'f');
    assert.equal(text(el('#jobCount')), '1');
    assert.equal(text(el('#speedValue')), '2.0');
    el('[data-view="board"]').click();
    assert.equal(text(el('#jobCount')), '6');
    T.state.jobs = [];
    T.renderJobs();
    assert.equal(document.querySelectorAll('#jobList .lane-empty').length, 3);
    assert.equal(text(el('#speedValue')), '0');
  } finally { Object.assign(T.state, saved); T.renderJobs(); }
});

await test('Douyin session error opens the right login target and offers a new link or retry', () => {
  const original = T.state.boot.platforms;
  const scan = mockApi.browser_login_scan;
  try {
    mockApi.browser_login_scan = async () => ({ detected: [], browsers: [] });
    T.state.boot.platforms = { groups: [{items: [{ name: '抖音', login_url: 'https://www.douyin.com' }]}] };
    const err = { error_action: 'douyin', error_kind: 'login', login: true, error: '请复制链接' };
    T.showParseError(err);
    assert.ok(el('[data-err-action="replace-link"]') && el('[data-err-action="retry"]'));
    assert.equal(text(el('#btnErrLogin')), '登录抖音');
    el('#btnErrLogin').click();
    assert.equal(T.WIZ.platform.name, '抖音');
    const card = T.jobHtml({ ...err, id: 'demo', status: 'error' });
    assert.match(card, /登录抖音/);
    assert.match(card, /重新解析/);
  } finally {
    T.closeLoginWizard();
    T.state.boot.platforms = original;
    mockApi.browser_login_scan = scan;
  }
});

await test('Star opens only the project and floating visibility follows tray state', async () => {
  const oldOpen = mockApi.open_url, oldPoll = mockApi.poll;
  const targets = [];
  try {
    mockApi.open_url = async (url) => { targets.push(url); return true; };
    T.bindNav();
    await el('#btnStar').onclick();
    assert.deepEqual(targets, ['https://github.com/HELIX-AISTUDIO/yt-dlp-desktop']);
    for (const on of [true, false, true]) {
      mockApi.poll = async () => ({ jobs: [], floating_enabled: on });
      await T.pollOnce();
      assert.equal(el('#setFloating').checked, on);
      assert.equal(el('#btnEdge').getAttribute('aria-pressed'), String(on));
    }
  } finally { mockApi.open_url = oldOpen; mockApi.poll = oldPoll; }
});

for (const [status, name, extra] of results) {
  console.log(status, name);
  if (extra) console.error(extra);
}
console.log(`${results.filter((r) => r[0] === 'ok').length}/${results.length} frontend tests passed`);
process.exit(results.some((r) => r[0] === 'FAIL') ? 1 : 0);
