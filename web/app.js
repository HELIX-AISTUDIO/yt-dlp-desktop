'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  boot: null,
  settings: {},
  loginInfo: { active: false, platforms: {}, label: '' },
  result: null,
  selected: new Set(),
  parseOpts: { qualityIdx: 0, mode: 'video', subs: false, sections: '' },
  parseToken: null,
  parseInput: '',
  parseCancel: false,
  pausingAll: false,
  jobs: [],
  jobsJson: '',
  prevStatus: {},
  parsing: false,
  health: {},
  extFilter: '',
  extShowBroken: false,
  extLimit: 240,
  platformFilter: '',
  lastToastAt: 0,
  activePage: 'download',
  urlMode: 'single',
  batch: null,
  batchOpts: { quality: 'auto', mode: 'video', subs: false, sections: '' },
  speedHist: {},
  jobFilter: 'all',
  jobView: 'board',
  totalSpeeds: [],
  jobQuery: '',
  updateInfo: null,
  updateChecking: false,
  updatePhase: 'idle',
  updateState: null,
  updPoll: null,
  updModalOpen: false,
  lastUpdateCheckAt: 0,
  pendingUpdateModal: null,
  autoNotifiedVersion: '',
};

const modalStack = [];
const modalFocusMap = new Map();
const MODAL_Z_BASE = 900;
const MODAL_Z_STEP = 10;

function isModalVisible(m) {
  return !!(m && m.classList && !m.classList.contains('hidden'));
}
function getModalPanel(m) {
  if (!m) return null;
  return m.querySelector('[role="dialog"], [role="alertdialog"], .modal-card, .clip-card') || m;
}
function isElementFocusable(el, root) {
  if (!el || el.disabled) return false;
  let cur = el;
  while (cur && cur !== root && cur !== document.body) {
    if (cur.classList && cur.classList.contains('hidden')) return false;
    if (cur.hasAttribute && cur.hasAttribute('hidden')) return false;
    if (cur.style && (cur.style.display === 'none' || cur.style.visibility === 'hidden')) return false;
    if (cur.tagName === 'DETAILS' && !cur.open && cur !== el) {
      const directSummary = Array.from(cur.children).find((c) => c.tagName === 'SUMMARY');
      if (!directSummary || (el !== directSummary && !directSummary.contains(el))) return false;
    }
    try {
      const cs = window.getComputedStyle(cur);
      if (cs && (cs.display === 'none' || cs.visibility === 'hidden')) return false;
    } catch (_) { /* ignore */ }
    cur = cur.parentElement;
  }
  return true;
}
function getModalFocusables(m) {
  if (!m) return [];
  return $$('button, input, select, textarea, a[href], summary, [tabindex]:not([tabindex="-1"])', m)
    .filter((el) => isElementFocusable(el, m));
}
function syncModalStackZ() {
  for (let i = modalStack.length - 1; i >= 0; i--) {
    if (!isModalVisible(modalStack[i])) modalStack.splice(i, 1);
  }
  modalStack.forEach((m, idx) => {
    m.style.zIndex = String(MODAL_Z_BASE + idx * MODAL_Z_STEP);
  });
}
function getTopModal() {
  syncModalStackZ();
  if (modalStack.length) return modalStack[modalStack.length - 1];
  const visible = $$('.modal').filter(isModalVisible);
  return visible.length ? visible[visible.length - 1] : null;
}
function focusFirstInModal(m, preferredEl) {
  if (!isModalVisible(m)) return;
  if (getTopModal() !== m) return;
  if (preferredEl && m.contains(preferredEl) && isElementFocusable(preferredEl, m)) {
    try { preferredEl.focus({ preventScroll: true }); return; } catch (_) { /* fallback */ }
  }
  const auto = m.querySelector('[data-autofocus]');
  if (auto && isElementFocusable(auto, m)) {
    try { auto.focus({ preventScroll: true }); return; } catch (_) { /* fallback */ }
  }
  const focusables = getModalFocusables(m);
  if (focusables.length) {
    try { focusables[0].focus({ preventScroll: true }); return; } catch (_) { /* fallback */ }
  }
  const panel = getModalPanel(m);
  if (panel) {
    if (!panel.hasAttribute('tabindex')) panel.setAttribute('tabindex', '-1');
    try { panel.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
  }
}
function rememberModalFocus(m) {
  if (!m) return;
  if (isModalVisible(m) && modalFocusMap.has(m)) return;
  modalFocusMap.set(m, document.activeElement);
}
function restoreModalFocus(m) {
  const prev = m ? modalFocusMap.get(m) : null;
  if (m) modalFocusMap.delete(m);
  const top = getTopModal();
  if (top) {
    if (prev && prev.focus && prev.isConnected !== false && top.contains(prev) && isElementFocusable(prev, top)) {
      try { prev.focus({ preventScroll: true }); return; } catch (_) { /* fallback */ }
    }
    focusFirstInModal(top);
    return;
  }
  if (prev && prev.focus && prev.isConnected !== false && (!prev.closest || !prev.closest('.modal.hidden')) && isElementFocusable(prev, document.body)) {
    try { prev.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
  }
}
function pushModal(m, preferredEl) {
  if (!m) return;
  const alreadyOpen = isModalVisible(m);
  if (!alreadyOpen) {
    rememberModalFocus(m);
    m.classList.remove('hidden');
    m.setAttribute('aria-hidden', 'false');
  }
  const idx = modalStack.indexOf(m);
  if (idx >= 0) modalStack.splice(idx, 1);
  modalStack.push(m);
  syncModalStackZ();
  focusFirstInModal(m, preferredEl);
}
function popModal(m) {
  if (!m) return;
  const idx = modalStack.indexOf(m);
  if (idx >= 0) modalStack.splice(idx, 1);
  m.classList.add('hidden');
  m.setAttribute('aria-hidden', 'true');
  m.style.zIndex = '';
  syncModalStackZ();
  restoreModalFocus(m);
  if (modalStack.length === 0 && typeof flushPendingUpdateModal === 'function') {
    flushPendingUpdateModal();
  }
}

const SUPPORTED_VIDEO_HOSTS = [
  'bilibili.com', 'b23.tv', 'bili2233.cn', 'bilibili.tv', 'youtube.com', 'youtu.be',
  'douyin.com', 'iesdouyin.com', 'ixigua.com', 'xiaohongshu.com', 'xhslink.com',
  'weibo.com', 'weibo.cn', 'weibo.tv', 'acfun.cn', 'youku.com', 'iqiyi.com', 'v.qq.com',
  'qq.com', 'sohu.com', 'douyu.com', 'huya.com', 'zhihu.com', 'baidu.com', 'haokan.baidu.com',
  'tiktok.com', 'x.com', 'twitter.com', 't.co', 'instagram.com', 'facebook.com', 'fb.watch',
  'twitch.tv', 'reddit.com', 'redd.it', 'vimeo.com', 'dailymotion.com', 'nicovideo.jp',
  'music.163.com', '163.com', 'soundcloud.com', 'bandcamp.com', 'kuaishou.com', 'pipix.com',
  'pearvideo.com', 'miaopai.com', 'hongguoduanju.com', 'novelquickapp.com',
];
const SUPPORTED_MEDIA_EXT_RE = /\.(mp4|m3u8|mpd|webm|flv|mkv|mov|ts)$/i;
function isLocalSupportedUrl(rawUrl) {
  let host = '';
  try { host = (new URL(rawUrl).hostname || '').toLowerCase(); } catch (_) { return false; }
  if (!host) return false;
  if (SUPPORTED_VIDEO_HOSTS.some((h) => host === h || host.endsWith('.' + h))) return true;
  const groups = (state.boot && state.boot.platforms && state.boot.platforms.groups) || [];
  for (const g of groups) {
    for (const it of (g.items || [])) {
      const domains = String(it.domain || '').toLowerCase().split(/[/,，、\s]+/).filter((d) => d.includes('.'));
      if (domains.some((d) => host === d || host.endsWith('.' + d))) return true;
    }
  }
  const cleanPath = String(rawUrl || '').split('?', 1)[0].split('#', 1)[0];
  return SUPPORTED_MEDIA_EXT_RE.test(cleanPath);
}
function extractLocalSupportedLinks(text) {
  const raw = String(text || '');
  const urls = [];
  const seen = new Set();
  const seenBv = new Set();
  const urlRe = /https?:\/\/[^\s<>"'，。；！？、）】》\[\]]+/gi;
  const bvRe = /\b(BV[0-9A-Za-z]{10})\b(\?[^\s<>"'，。；！？、）】》\[\]]+)?/g;
  let m;
  while ((m = urlRe.exec(raw)) !== null) {
    const u = m[0].replace(/[).,;:!?\]}>'"，。；：！？）】》]+$/g, '');
    if (!isLocalSupportedUrl(u) || seen.has(u)) continue;
    seen.add(u);
    urls.push(u);
    const bm = u.match(/\b(BV[0-9A-Za-z]{10})\b/);
    if (bm) seenBv.add(bm[1]);
  }
  const outsideUrls = raw.replace(urlRe, ' ');
  while ((m = bvRe.exec(outsideUrls)) !== null) {
    const bv = m[1];
    if (!m[2] && seenBv.has(bv)) continue;
    seenBv.add(bv);
    const u = 'https://www.bilibili.com/video/' + bv + (m[2] || '').replace(/[).,;:!?]+$/, '');
    if (!seen.has(u)) { seen.add(u); urls.push(u); }
  }
  return urls;
}

const QUICK_PLATFORMS = ['哔哩哔哩', 'YouTube', '抖音', '微信视频号', '小红书', '微博', 'TikTok', 'X（Twitter）', '网易云音乐'];
const PAGE_CRUMBS = { download: '下载中心', platforms: '支持平台', settings: '设置' };
const PAGE_TITLES = { download: 'yt-dlp', platforms: '支持平台 - yt-dlp', settings: '设置 - yt-dlp' };
const CRUMB_ICONS = {
  download: '<path d="M12 4.5v10.5m0 0 4.2-4.2M12 15l-4.2-4.2"/><path d="M5 19.5h14"/>',
  platforms: '<rect x="4" y="4" width="6.5" height="6.5" rx="1.6"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6"/>',
  settings: '<path d="M4 7h9.5m4.7 0H20M4 17h2.8m4.7 0H20"/><circle cx="16" cy="7" r="2.3"/><circle cx="8.2" cy="17" r="2.3"/>',
};

const ICON = {
  play: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8.5 5.6v12.8l10.4-6.4z"/></svg>',
  folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5A1.5 1.5 0 0 1 5 6h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v8A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5z"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="5 12.5 10 17.5 19 7"/></svg>',
  inbox: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v10.5m0 0 4-4m-4 4-4-4"/><path d="M5 19.5h14"/></svg>',
  clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/></svg>',
  x: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 6l12 12M18 6 6 18"/></svg>',
  link: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>',
};
const BATCH_QUALITIES = [
  { id: 'auto', label: '最佳画质（自动）', selector: 'bv*+ba/b' },
  { id: 'h1080', label: '最高 1080p', selector: 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b' },
  { id: 'h720', label: '最高 720p', selector: 'bv*[height<=720]+ba/b[height<=720]/bv*+ba/b' },
  { id: 'h480', label: '最高 480p（省流量）', selector: 'bv*[height<=480]+ba/b[height<=480]/bv*+ba/b' },
];

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function safeThumb(u) {
  const s = String(u || '').trim();
  return /^https:\/\/[^\s"'<>]+$/i.test(s) ? s : '';
}
function safeColor(c) {
  const s = String(c || '').trim();
  return /^#[0-9a-fA-F]{3,8}$/.test(s) ? s : '#8f8f8f';
}
function safeLogo(s) {
  const v = String(s || '').trim();
  return /^[\w.-]+\.(png|svg|webp)$/i.test(v) ? v : '';
}
function applyDynamicStyles(root = document) {
  if (!root || !root.querySelectorAll) return;
  root.querySelectorAll('[data-dot-color]').forEach((el) => {
    const c = el.dataset.dotColor;
    if (c) el.style.setProperty('--c', c);
  });
  root.querySelectorAll('[data-bar-pct]').forEach((el) => {
    const v = Number(el.dataset.barPct);
    if (Number.isFinite(v)) el.style.width = Math.max(0, Math.min(100, v)) + '%';
  });
  root.querySelectorAll('[data-spark-h]').forEach((el) => {
    const h = Number(el.dataset.sparkH);
    if (Number.isFinite(h)) el.style.height = Math.max(2, Math.min(20, h)) + 'px';
  });
}
async function copyTextToClipboard(text) {
  const val = String(text || '');
  if (!val) return false;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(val);
      return true;
    }
  } catch (_) { /* fallback below */ }
  try {
    const ta = document.createElement('textarea');
    ta.value = val;
    ta.setAttribute('readonly', 'readonly');
    ta.className = 'sr-copy-area';
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    ta.style.top = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = !!(document.execCommand && document.execCommand('copy'));
    ta.remove();
    return ok;
  } catch (_) {
    return false;
  }
}
function detailBlockHtml(cls, summaryLabel, detailText, extraAttr = '') {
  return `<details class="${cls}"${extraAttr}><summary>${esc(summaryLabel)}</summary><div class="detail-bar"><button type="button" class="btn ghost sm btn-copy-detail" data-copy-detail="1">复制详情</button></div><pre>${esc(detailText)}</pre></details>`;
}
function resolvePreferredMode(hasSubs) {
  const raw = String((state.settings && state.settings.preferred_mode) || 'video');
  const mode = ['video', 'audio', 'subs', 'thumb'].includes(raw) ? raw : 'video';
  if (mode === 'subs' && hasSubs === false) return 'video';
  return mode;
}
function pickPreferredQualityIdx(qualities, pref) {
  if (!Array.isArray(qualities) || !qualities.length) return 0;
  const p = String(pref || (state.settings && state.settings.preferred_quality) || 'best');
  if (p === 'best') return 0;
  const target = Number(p);
  if (!Number.isFinite(target) || target <= 0) return 0;
  const exact = qualities.findIndex((x) => Number(x && x.height) === target);
  if (exact >= 0) return exact;
  let bestLeIdx = -1;
  let bestLeH = -1;
  qualities.forEach((x, idx) => {
    const h = Number(x && x.height) || 0;
    if (h > 0 && h <= target && h > bestLeH) { bestLeH = h; bestLeIdx = idx; }
  });
  if (bestLeIdx >= 0) return bestLeIdx;
  let nearIdx = 0;
  let nearDiff = Infinity;
  qualities.forEach((x, idx) => {
    const h = Number(x && x.height) || 0;
    if (h > 0) {
      const d = Math.abs(h - target);
      if (d < nearDiff) { nearDiff = d; nearIdx = idx; }
    }
  });
  return nearIdx;
}
function pickBatchQualityId(pref) {
  const p = String(pref || (state.settings && state.settings.preferred_quality) || 'best');
  if (p === '1080') return 'h1080';
  if (p === '720') return 'h720';
  if (p === '480') return 'h480';
  return 'auto';
}
document.addEventListener('click', async (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('[data-copy-detail]') : null;
  if (!btn) return;
  ev.preventDefault();
  ev.stopPropagation();
  const det = btn.closest('details');
  const pre = det ? det.querySelector('pre') : null;
  const txt = pre ? pre.textContent : '';
  if (!txt) { toast('没有可复制的详情', 'warn'); return; }
  const ok = await copyTextToClipboard(txt);
  toast(ok ? '已复制详情到剪贴板' : '复制失败，请手动选中复制', ok ? 'ok' : 'warn');
});
document.addEventListener('error', (e) => {
  const t = e.target;
  if (t && t.tagName === 'IMG' && t.dataset.thumbErr === '1') {
    const box = t.parentElement;
    try { t.remove(); } catch (_) { /* ignore */ }
    if (box && (box.classList.contains('job-thumb') || box.classList.contains('pl-thumb')) && !box.querySelector('svg')) {
      try { box.insertAdjacentHTML('beforeend', ICON.play); } catch (_) { /* ignore */ }
    }
  }
}, true);
function api(name, ...args) {
  return window.pywebview.api[name](...args);
}
function humanBytes(n) {
  n = Number(n) || 0;
  if (!n) return '';
  if (n < 1024) return n.toFixed(0) + ' B';
  const units = ['KB', 'MB', 'GB', 'TB'];
  let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
  return (n >= 100 ? n.toFixed(0) : n.toFixed(1)) + ' ' + units[i];
}
function toast(msg, type = 'info') {
  const box = $('#toasts');
  if (!box) return;
  while (box.children.length >= 3) { try { box.removeChild(box.firstElementChild); } catch (_) { break; } }
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.innerHTML = '<span class="t-dot"></span><span>' + esc(msg) + '</span>';
  box.appendChild(el);
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 280); }, type === 'err' ? 4500 : 2600);
}
function toastThrottled(msg, type) {
  const now = Date.now();
  if (now - state.lastToastAt > 1400) { state.lastToastAt = now; toast(msg, type); }
}

/* ============================================================
   boot
   ============================================================ */
let booted = false;
function tryBoot() {
  if (booted || state.boot) return;
  if (window.pywebview && window.pywebview.api) {
    booted = true;
    boot();
  }
}
window.addEventListener('pywebviewready', tryBoot);
window.addEventListener('DOMContentLoaded', () => {
  setTimeout(tryBoot, 250);
  let tries = 0;
  const timer = setInterval(() => {
    tries++;
    if (booted) { clearInterval(timer); return; }
    tryBoot();
    if (tries > 24) {
      clearInterval(timer);
      if (!booted && !window.pywebview) {
        document.body.insertAdjacentHTML('beforeend', '<div class="boot-fallback">未能连接到桌面后端，请通过 yt-dlp 桌面程序启动。</div>');
      }
    }
  }, 250);
});

async function pollEnvStatusAsync() {
  if (!state.boot || !state.boot.env_probing) return;
  for (let i = 0; i < 30; i++) {
    await new Promise((r) => setTimeout(r, 350));
    if (!state.boot) return;
    let st = null;
    try { st = await api('env_status'); } catch (_) { st = null; }
    if (!st || !st.ok) break;
    if (st.ytdlp_version) state.boot.ytdlp_version = st.ytdlp_version;
    if (st.ffmpeg_version) state.boot.ffmpeg_version = st.ffmpeg_version;
    if (Array.isArray(st.runtimes)) state.boot.runtimes = st.runtimes;
    state.boot.ytdlp_ok = !!st.ytdlp_ok;
    state.boot.ffmpeg_ok = !!st.ffmpeg_ok;
    state.boot.env_probing = !st.done;
    if (welcomeOpen) renderWelcomeEnv();
    if (st.done) break;
  }
}

function maybeCheckUpdateOnResume() {
  if (state.settings.auto_check_update === false || state.updateChecking || updatePhaseActive()) return;
  if (document.visibilityState === 'hidden') return;
  if (Date.now() - Number(state.lastUpdateCheckAt || 0) >= 15 * 60 * 1000) {
    checkAppUpdate(false);
  }
}

async function boot() {
  try {
    state.boot = await api('bootstrap');
  } catch (e) {
    document.body.insertAdjacentHTML('beforeend', `<div class="boot-error">初始化失败：${esc(e)}</div>`);
    return;
  }
  state.settings = state.boot.settings || {};
  state.loginInfo = state.boot.login || { active: false, platforms: {}, label: '' };
  applyTheme();
  applySidebar();
  renderQuickPlatforms();
  renderAbout();
  renderSideFoot();
  applySettingsToUI();
  renderLoginStatus();
  renderPlatforms();
  const hm = $('#hintMore');
  if (hm && state.boot.extractors) hm.textContent = `支持 ${Number(state.boot.extractors.working || 0).toLocaleString()} 个站点，粘贴链接即可解析视频。`;
  renderJobs();
  bindNav();
  bindConfirm();
  bindDownload();
  bindUrlModes();
  bindClipboard();
  bindUpdateUI();
  bindWelcome();
  bindJobTools();
  bindCloseModal();
  bindExtraSettings();
  bindSettings();
  bindPlatforms();
  bindWizard();
  bindKeys();
  startClipboardWatch();
  renderUpdateSection();
  const lp = (state.boot.ui && state.boot.ui.last_page) || state.settings.last_page;
  if (lp && lp !== 'download') switchPage(lp);
  renderLoginProfiles();
  if (!state.settings.onboarded) {
    setTimeout(() => { if (!anyModalOpen()) openWelcome(); }, 950);
  }
  if (state.settings.auto_check_update !== false) {
    state.lastUpdateCheckAt = Date.now();
    setTimeout(() => { checkAppUpdate(false); }, 2000);
  }
  setInterval(() => {
    if (state.settings.auto_check_update !== false && !state.updateChecking && !updatePhaseActive()) checkAppUpdate(false);
  }, 30 * 60 * 1000);
  window.addEventListener('focus', maybeCheckUpdateOnResume);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') maybeCheckUpdateOnResume();
  });
  pollOnce();
  setInterval(pollOnce, 500);
  if (state.boot.env_probing) pollEnvStatusAsync();
  if (Number(state.boot.interrupted_jobs || 0) > 0) {
    setTimeout(() => toast(`上次退出时有 ${state.boot.interrupted_jobs} 个任务已暂停，点击对应任务的「继续」可恢复下载`, 'warn'), 600);
  }
  if (!state.boot.ytdlp_ok) toast('未找到 yt-dlp 核心组件，下载功能不可用', 'err');
}

/* ============================================================
   theme / nav
   ============================================================ */
function applyTheme() {
  const t = state.settings.theme === 'dark' ? 'dark' : 'light';
  if (document.body.dataset.theme !== t) {
    document.body.classList.add('theme-switching');
    document.body.dataset.theme = t;
    void document.body.offsetWidth;
    requestAnimationFrame(() => document.body.classList.remove('theme-switching'));
  }
  const btn = $('#btnTheme');
  if (btn) btn.title = t === 'dark' ? '切换到纯白主题' : '切换到纯黑主题';
}

function switchPage(page) {
  const changed = state.activePage !== page;
  state.activePage = page;
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.page === page));
  $$('.page').forEach((p) => p.classList.toggle('active', p.id === 'page-' + page));
  const crumb = $('#crumbText'); if (crumb) crumb.textContent = PAGE_CRUMBS[page] || '';
  const ci = $('#crumbIcon'); if (ci) ci.innerHTML = CRUMB_ICONS[page] || '';
  document.title = PAGE_TITLES[page] || 'yt-dlp';
  const main = $('#main'); if (main) main.scrollTop = 0;
  if (changed) {
    state.settings.last_page = page;
    try { api('save_last_page', page); } catch (e) { /* ignore */ }
  }
}
function bindNav() {
  $('#btnStar').onclick = async () => {
    try {
      if (await api('open_url', 'https://github.com/HELIX-AISTUDIO/yt-dlp-desktop')) return;
    } catch (_) { /* show the same fallback for a failed bridge call */ }
    toast('无法打开 GitHub，请检查默认浏览器', 'warn');
  };
  $$('.nav-item').forEach((b) => { b.onclick = () => {
    if (b.dataset.page === 'platforms' && state.platformFilter) setFilter('', 'nav');
    if (b.dataset.page === 'download' && state.jobFilter !== 'all') {
      state.jobFilter = 'all';
      renderJobs();
    }
    switchPage(b.dataset.page);
  }; });
  const toggle = $('#btnSideToggle');
  if (toggle) toggle.onclick = async () => {
    const saving = setSetting('sidebar_collapsed', !state.settings.sidebar_collapsed, { silent: true });
    applySidebar();
    if (!await saving) applySidebar();
  };
  const st = $('#sideStatus');
  if (st) st.addEventListener('click', (e) => {
    const row = e.target.closest('[data-side-action]');
    if (!row) return;
    if (row.dataset.sideAction === 'login') openLoginWizard();
    else switchPage('settings');
  });
  const sf = $('#sideFoot');
  if (sf) sf.addEventListener('click', (e) => {
    const b = e.target.closest('[data-side-foot]');
    if (!b) return;
    if (b.dataset.sideFoot === 'out') { api('open_output_dir'); }
    else if (b.dataset.sideFoot === 'help') {
      const hb = $('#btnHelp');
      if (hb) hb.click(); else openWelcome();
    }
  });
}

function applySidebar() {
  const collapsed = !!state.settings.sidebar_collapsed;
  document.body.dataset.side = collapsed ? 'collapsed' : 'expanded';
  for (const tree of $$('.side-tree')) {
    if (collapsed && tree.dataset.wasOpen == null) {
      tree.dataset.wasOpen = String(tree.open);
      tree.open = true;
    } else if (!collapsed && tree.dataset.wasOpen != null) {
      tree.open = tree.dataset.wasOpen === 'true';
      delete tree.dataset.wasOpen;
    }
  }
  const btn = $('#btnSideToggle');
  if (btn) {
    btn.title = collapsed ? '展开侧栏' : '收起侧栏';
    btn.setAttribute('aria-expanded', String(!collapsed));
  }
  $$('.nav-item').forEach((b) => {
    const span = b.querySelector('span');
    const label = span ? span.textContent.trim() : '';
    if (collapsed && label) b.title = label; else b.removeAttribute('title');
  });
}

/* ============================================================
   sidebar status / about
   ============================================================ */
function stRow(color, name, val, title, action) {
  const tip = `${name}：${val}${title ? ' · ' + title : ''}${action === 'login' ? '（点击登录）' : (action === 'settings' ? '（点击查看设置）' : '')}`;
  return `<button type="button" class="st-row" ${action ? `data-side-action="${action}"` : ''} title="${esc(tip)}"><span class="st-dot ${color}"></span><span class="st-name">${esc(name)}</span><span class="st-val">${esc(val)}</span></button>`;
}
function loggedPlatformNames() {
  const p = (state.loginInfo && state.loginInfo.platforms) || {};
  return Object.keys(p);
}
function isLoggedInPlatform(name) {
  return !!(state.loginInfo && state.loginInfo.platforms && state.loginInfo.platforms[name]);
}
function isVerifiedPlatform(name) {
  const h = (state.health || {})[name];
  return !!(h && h.checked && h.valid === true);
}
function isExpiredPlatform(name) {
  const h = (state.health || {})[name];
  return !!(h && h.checked && h.valid === false);
}
let healthRequest = 0;
let accountRevision = 0;
function invalidateLoginHealth() {
  accountRevision++;
  healthRequest++;
  state.health = {};
  const out = $('#loginHealth');
  if (out) { out.className = 'hint-inline'; out.textContent = ''; }
}
async function refreshLoginOverview() {
  invalidateLoginHealth();
  const revision = accountRevision;
  try {
    const ov = await api('login_overview');
    if (revision !== accountRevision) return;
    if (ov) {
      state.loginInfo = ov;
      if (ov.settings) state.settings = ov.settings;
    }
  } catch (e) { /* ignore */ }
  renderLoginStatus();
  renderPlatforms();
  if (WIZ.open && WIZ.step === 'pick') renderWizard();
  renderLoginProfiles();
}
function loginState() {
  const s = state.settings || {};
  const names = loggedPlatformNames();
  const namesTxt = names.join('、');
  const verified = names.filter(isVerifiedPlatform);
  const vCount = verified.length;
  const formatStatus = () => {
    if (vCount > 0 && vCount === names.length) {
      return { short: `已验证 · ${vCount} 平台`, title: `已验证有效 · ${namesTxt}` };
    }
    if (vCount > 0) {
      return {
        short: `已验证 ${vCount}/${names.length} 平台`,
        title: `已验证 ${vCount} 个平台（另有 ${names.length - vCount} 个未在线验证）· ${namesTxt}`,
      };
    }
    return { short: `已保存 · ${names.length} 平台`, title: `已检测到 Cookie（未在线验证）· ${namesTxt}` };
  };
  if (s.cookie_mode === 'browser') {
    const lbl = (state.boot.browser_labels || {})[s.browser] || s.browser || '浏览器';
    if (!names.length) {
      return {
        active: false, configured: true, source: lbl, short: '未识别登录态', title: '未识别到已登录平台',
        detail: `${lbl} Cookie 中未找到已登录平台`,
      };
    }
    const st = formatStatus();
    return {
      active: true, configured: true, source: lbl, short: st.short, title: st.title,
      detail: vCount > 0 ? `来源 ${lbl} · 在线校验已通过` : `来源 ${lbl} · 可在设置中「检查登录态」`,
    };
  }
  if (s.cookie_mode === 'file') {
    const path = String(s.cookies_file || '');
    const name = path.split(/[\\/]/).pop() || 'cookies.txt';
    const embedded = s.login_origin === 'embedded' || (!s.login_origin && /yt-dlp-desktop/i.test(path) && name === 'cookies.txt');
    if (!names.length) {
      return {
        active: false, configured: true, source: embedded ? '应用内登录' : 'cookies.txt', short: '未识别登录态', title: '未识别到已登录平台',
        detail: embedded ? '已保存的 Cookie 中未找到已登录平台' : 'cookies.txt 中未找到已登录平台',
      };
    }
    const st = formatStatus();
    return {
      active: true, configured: true, source: embedded ? '应用内登录' : 'cookies.txt',
      short: st.short, title: st.title,
      detail: vCount > 0
        ? (embedded ? '应用内登录 · 本机保存 · 在线校验已通过' : 'cookies.txt 文件 · 在线校验已通过')
        : (embedded ? '应用内登录 · 本机保存 · 可在设置中检查登录态' : 'cookies.txt 文件 · 可在设置中检查登录态'),
    };
  }
  return {
    active: false, configured: false, source: '', short: '未登录', title: '未登录',
    detail: '公开内容可直接下载',
  };
}
function logoImg(it, cls = '') {
  const src = safeLogo(it && it.logo);
  if (!src) return `<span class="p-dot" data-dot-color="${safeColor(it && it.color)}"></span>`;
  return `<img class="logo-img ${cls}" src="logos/${esc(src)}" alt="" draggable="false">`;
}
function renderSideStatus() {
  const ls = loginState();
  const verified = loggedPlatformNames().filter(isVerifiedPlatform).length;
  const el = $('#sideStatus');
  if (el) el.innerHTML = stRow(verified ? 'green' : 'gray', '平台账号', ls.short, ls.detail, 'login');
}
function renderAbout() { /* backend info hidden from UI */ }

function renderSideFoot() {
  const el = $('#sideFoot');
  if (!el) return;
  const ver = (state.boot && state.boot.app && state.boot.app.version) || '';
  $('#sideVersion').textContent = ver ? `v${ver}` : '';
  el.innerHTML = `<button type="button" class="side-foot-btn" data-side-foot="help">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M9.6 9.3a2.5 2.5 0 1 1 3.6 2.2c-.8.5-1.2 1-1.2 1.9"/><circle cx="12" cy="17" r=".7" fill="currentColor" stroke="none"/></svg>
      <span>使用引导</span></button>
    <button type="button" class="side-foot-btn" data-side-foot="out">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5A1.5 1.5 0 0 1 5 6h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v8A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5z"/></svg>
      <span>下载文件夹</span></button>`;
}


function renderLoginStatus() {
  const ls = loginState();
  const names = loggedPlatformNames();
  const verified = names.filter(isVerifiedPlatform);
  const row = $('#loginStatusRow');
  if (row) {
    row.innerHTML = `<span class="st-dot ${ls.active ? (verified.length ? 'green' : 'gray') : 'gray'}"></span><div class="login-txt"><div class="login-ttl">${esc(ls.title)}</div><div class="login-sub">${esc(ls.detail)}</div></div>`;
  }
  const tag = $('#loginTag');
  if (tag) {
    tag.classList.toggle('hidden', !ls.active);
    if (ls.active) {
      tag.textContent = verified.length ? `已验证 ${verified.length} 个平台` : '已保存 Cookie（未在线验证）';
      tag.className = 'tag ' + (verified.length ? 'ok' : 'mute');
    }
  }
  const lo = $('#btnLogout'); if (lo) lo.classList.toggle('hidden', !(ls.active || ls.configured));
  const btn = $('#btnOpenLogin'); if (btn) btn.textContent = ls.active ? '刷新 / 更换账号' : '登录平台账号';
  renderSideStatus();
}
function renderQuickPlatforms() {
  const all = state.boot.platforms.groups.flatMap((g) => g.items);
  const chips = QUICK_PLATFORMS.map((name) => {
    const it = all.find((x) => x.name === name);
    if (!it) return '';
    const label = it.name === '哔哩哔哩' ? 'B站' : it.name === '微信视频号' ? '视频号' : it.name.replace('（Twitter）', '');
    return `<button type="button" class="hint-chip" data-quick="${esc(it.name)}" title="查看 ${esc(it.name)} 支持情况">${logoImg(it)}<span>${esc(label)}</span></button>`;
  }).join('');
  const qp = $('#quickPlatforms');
  if (qp) {
    qp.innerHTML = chips;
    applyDynamicStyles(qp);
  }
  $$('#quickPlatforms [data-quick]').forEach((el) => {
    el.onclick = () => {
      switchPage('platforms');
      setFilter(el.dataset.quick, 'none');
    };
  });
}

/* ============================================================
   download page
   ============================================================ */
function findPlatform(extractor) {
  const ext = (extractor || '').toLowerCase();
  for (const g of state.boot.platforms.groups) {
    for (const it of g.items) {
      if ((it.match || []).some((m) => ext.includes(m.toLowerCase()))) {
        if (it.short === 'G' && it.name.startsWith('任意网页')) {
          return Object.assign({}, it, { name: '通用解析', short: 'WEB' });
        }
        return it;
      }
    }
  }
  return { name: extractor || '网页', short: 'WEB', color: '#8f8f8f' };
}

function focusShareInput() {
  setUrlMode('single');
  const input = $('#urlInput');
  input.focus();
  input.select();
  input.scrollIntoView?.({ block: 'center' });
}

function showParseError(res) {
  const box = $('#parseError');
  if (res && res.cancelled) { box.classList.add('hidden'); return; }
  const action = res.error_action || '';
  const kind = res.error_kind || '';
  const login = !!res.login || action === 'login';
  const detail = String(res.detail || '').trim();
  const btns = [];
  if (action === 'xhs') {
    btns.push('<button type="button" class="btn primary" data-err-action="replace-link">重新粘贴链接</button>',
      '<button type="button" class="btn ghost" id="btnErrLogin">登录小红书</button>');
  } else if (action === 'douyin') {
    btns.push('<button type="button" class="btn primary" id="btnErrLogin">登录抖音</button>',
      '<button type="button" class="btn ghost" data-err-action="replace-link">重新粘贴链接</button>',
      '<button type="button" class="btn ghost" data-err-action="retry">重试</button>');
  } else if (login) btns.push('<button type="button" class="btn primary" id="btnErrLogin">一键登录</button>');
  if (action === 'proxy' || action === 'settings' || action === 'output') {
    const lbl = action === 'proxy' ? '去设置代理' : action === 'output' ? '更改保存位置' : '去设置';
    btns.push(`<button type="button" class="btn ghost" data-err-action="${action === 'output' ? 'output' : 'settings'}">${lbl}</button>`);
  }
  if (action === 'retry') btns.push('<button type="button" class="btn ghost" data-err-action="retry">重试</button>');
  if (action === 'hongguo') btns.push('<button type="button" class="btn primary" data-err-action="hongguo-site">打开红果网页版</button>');
  if (kind === 'drm' || kind === 'unsupported') {
    btns.push('<button type="button" class="btn ghost" data-err-action="unsupported">查看不支持说明</button>');
  }
  const summaryLabel = action === 'hongguo' ? '说明与替代方式' : '查看技术详情';
  box.innerHTML = `<div class="alert-title"><span class="lab">解析失败</span><span>${esc(res.error || '未知错误')}</span>${btns.join('')}</div>` +
    (detail ? detailBlockHtml('alert-detail', summaryLabel, detail, action === 'hongguo' ? ' open' : '') : '');
  box.classList.remove('hidden');
  const b = $('#btnErrLogin'); if (b) b.onclick = () => openLoginWizard(action === 'xhs' ? '小红书' : action === 'douyin' ? '抖音' : undefined);
  const replace = box.querySelector('[data-err-action="replace-link"]');
  if (replace) replace.onclick = focusShareInput;
  const hg = box.querySelector('[data-err-action="hongguo-site"]');
  if (hg) hg.onclick = () => { try { api('open_url', 'https://hongguoduanju.com/'); } catch (_) { /* ignore */ } };
  const st = box.querySelector('[data-err-action="settings"]');
  if (st) st.onclick = () => {
    switchPage('settings');
    if (action === 'proxy') setTimeout(() => { const el = $('#setProxy'); if (el) { el.scrollIntoView({ block: 'center' }); el.focus(); } }, 120);
  };
  const oa = box.querySelector('[data-err-action="output"]');
  if (oa) oa.onclick = () => {
    switchPage('settings');
    setTimeout(() => { const el = $('#setOutputDir'); if (el) { el.scrollIntoView({ block: 'center' }); try { el.focus(); } catch (_) {} } }, 120);
  };
  const rt = box.querySelector('[data-err-action="retry"]');
  if (rt) rt.onclick = () => doParse();
  const un = box.querySelector('[data-err-action="unsupported"]');
  if (un) un.onclick = () => {
    switchPage('platforms');
    setTimeout(() => {
      const card = $('#unsupportedCard');
      if (card) { card.open = true; card.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
    }, 120);
  };
}
function channelShare(raw) {
  try {
    const u = new URL(String(raw || '').trim());
    if (!/^https?:$/.test(u.protocol) || u.username || u.password || u.port) return '';
    let id = '';
    if (u.hostname === 'weixin.qq.com') id = (u.pathname.match(/^\/sph\/([a-zA-Z0-9_-]{1,96})\/?$/) || [])[1];
    if (u.hostname === 'channels.weixin.qq.com' && /^\/finder-preview\/pages\/sph\/?$/.test(u.pathname)) id = u.searchParams.get('id');
    return id && /^[a-zA-Z0-9_-]{1,96}$/.test(id) ? 'https://weixin.qq.com/sph/' + id : '';
  } catch (_) { return ''; }
}

function showSchedule(show, when = 0) {
  $('#liveSchedule').classList.toggle('hidden', !show);
  $('#btnSchedule').setAttribute('aria-expanded', String(show));
  if (show) {
    if (when && Number.isFinite(Number(when))) {
      const t = new Date(Number(when) * 1000);
      if (Number.isFinite(t.getTime())) $('#liveAt').value = new Date(t.getTime() - t.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    }
    $('#liveAt').focus();
  }
}

function invalidateSingle() {
  const oldToken = state.parseToken;
  state.parseToken = null;
  state.parseInput = '';
  state.parsing = false;
  state.parseCancel = false;
  state.result = null;
  $('#parseLoading').classList.add('hidden');
  $('#parseError').classList.add('hidden');
  $('#btnParse').disabled = false;
  renderResult();
  if (oldToken) api('cancel_parse', oldToken).catch(() => {});
}

function syncUrlField() {
  const raw = $('#urlInput').value.trim();
  const share = state.urlMode === 'batch' ? '' : channelShare(raw);
  const button = $('#btnParse');
  if (state.parseInput && state.parseInput !== raw) invalidateSingle();
  $('#btnSchedule').classList.toggle('hidden', state.urlMode === 'batch');
  if (share || state.urlMode === 'batch') showSchedule(false);
  button.dataset.share = share;
  if (!state.parsing) button.textContent = '解析';
  return share;
}

async function scheduleLive() {
  const url = $('#urlInput').value.trim();
  if (!/^https?:\/\/\S+$/i.test(url) || channelShare(url)) { toast('请先输入直播间的完整链接', 'warn'); return; }
  const field = $('#liveAt');
  const at = field.value ? Math.floor(new Date(field.value).getTime() / 1000) : 0;
  if (!field.validity.valid || (field.value && (!at || at <= Date.now() / 1000))) {
    toast('请选择未来的时间，或清空时间立即等待', 'warn'); return;
  }
  const btn = $('#btnScheduleGo');
  btn.disabled = true;
  try {
    const previous = state.result;
    const known = previous && previous.url === url && previous.is_live;
    const title = known ? previous.title : '预约直播 · ' + new URL(url).hostname;
    const r = await api('start_downloads', [{ url, title, mode: 'video', is_live: true, wait_live: true,
      scheduled_at: at, subtitles: false, quality_label: '直播录制', selector: 'bv*+ba/b' }]);
    if (r && r.ok) {
      toast(r.skipped_existing ? '该直播已预约' : '已加入直播录制队列', 'ok');
      showSchedule(false); field.value = ''; pollOnce();
    } else toast(r?.error || '预约失败', 'err');
  } catch (_) { toast('预约失败，请检查链接', 'err'); }
  finally { btn.disabled = false; }
}

function setParseBtnLoading(on) {
  const btn = $('#btnParse');
  btn.disabled = on;
  btn.innerHTML = on ? '<span class="spinner"></span>解析中' : '解析';
  if (!on) syncUrlField();
}

function cancelParse() {
  if (!state.parsing) return;
  state.parseCancel = true;
  const btn = $('#btnCancelParse');
  if (btn) { btn.disabled = true; btn.textContent = '正在取消…'; }
  const token = state.parseToken;
  if (token) { try { api('cancel_parse', token); } catch (_) { /* ignore */ } }
}

async function doParse(confirmedShare = '') {
  const url = $('#urlInput').value.trim();
  if (state.parsing && url === state.parseInput) return;
  if (!url) { toast('请先粘贴视频链接', 'warn'); $('#urlInput').focus(); return; }
  ++batchRequest;
  const share = syncUrlField();
  // Background paste detection, automatic retries and login callbacks cannot submit a share.
  if (share && confirmedShare !== share) {
    state.result = null; renderResult();
    $('#parseError').classList.add('hidden');
    $('#btnParse').focus();
    return;
  }
  state.parsing = true;
  state.parseInput = url;
  state.result = null;
  state.parseCancel = false;
  const token = 'p' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  state.parseToken = token;
  $('#parseError').classList.add('hidden');
  $('#resultArea').innerHTML = '';
  $('#parseLoading').classList.remove('hidden');
  const cancelBtn = $('#btnCancelParse');
  if (cancelBtn) { cancelBtn.disabled = false; cancelBtn.textContent = '取消解析'; }
  setParseBtnLoading(true);
  try {
    const res = share ? await api('parse_url', share, token, null, share) : await api('parse_url', url, token);
    if (state.parseToken !== token || $('#urlInput').value.trim() !== url) return;
    if (state.parseCancel || (res && res.cancelled)) {
      state.result = null;
      $('#resultArea').innerHTML = '';
      toast('已取消解析', 'info');
    } else if (res && res.ok) {
      state.result = res;
      state.selected = new Set();
      if (res.kind === 'playlist') res.entries.forEach((_, i) => state.selected.add(i));
      const prefMode = resolvePreferredMode(res.kind === 'video' ? res.has_subtitles !== false : true);
      const prefQIdx = pickPreferredQualityIdx(res.qualities || [], state.settings.preferred_quality);
      state.parseOpts = { qualityIdx: prefQIdx, mode: res.has_thumbnail === false && prefMode === 'thumb' ? 'video' : prefMode,
        subs: !!state.settings.subtitles, sections: '', editing: false, skip: true };
      renderResult();
      const area = $('#resultArea');
      if (area && area.scrollIntoView) area.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } else {
      state.result = null;
      showParseError(res || { error: '解析失败', detail: '' });
      if (res?.error_kind === 'live' && !share) showSchedule(true);
    }
  } catch (e) {
    if (state.parseToken !== token || $('#urlInput').value.trim() !== url) return;
    state.result = null;
    if (state.parseCancel) toast('已取消解析', 'info');
    else showParseError({ error: '解析过程出现异常：' + e, detail: '' });
  } finally {
    if (state.parseToken !== token) return;
    state.parsing = false;
    state.parseToken = null;
    state.parseCancel = false;
    $('#parseLoading').classList.add('hidden');
    setParseBtnLoading(false);
    if (cancelBtn) { cancelBtn.disabled = false; cancelBtn.textContent = '取消解析'; }
  }
}

function renderResult() {
  const area = $('#resultArea');
  const res = state.result;
  if (!res) { area.innerHTML = ''; return; }
  if (res.kind === 'video') {
    area.innerHTML = videoResultHtml(res);
    applyDynamicStyles(area);
    bindVideoEvents();
  } else {
    area.innerHTML = playlistResultHtml(res);
    applyDynamicStyles(area);
    bindPlaylistEvents();
  }
}

function outputControls(opts, prefix = '', res = null) {
  if (res?.is_live) return '';
  return `<div class="output-controls">
    <label class="check" title="按作品、画质和时间段去重。取消勾选时已有文件将另存副本。">
      <input type="checkbox" id="${prefix}skipExisting" ${opts.skip === false ? '' : 'checked'}>跳过重复下载
    </label>
    <label class="check ${opts.mode === 'video' ? '' : 'hidden'}" id="${prefix}editGroup" title="优先选择 H.264 画面和 AAC 音频，封装为 MP4。源没有兼容编码时保留原编码。">
      <input type="checkbox" id="${prefix}editing" ${opts.editing ? 'checked' : ''}>剪辑兼容优先 · MP4
    </label>
    ${res?.chapters?.length ? `<label class="check" id="chapterChoice"><input id="byChapter" type="checkbox">按章节拆分（${res.chapters.length}）</label>` : ''}
  </div>`;
}

function bindOutputControls(opts, prefix = '') {
  const skip = $('#' + prefix + 'skipExisting');
  if (skip) skip.onchange = () => { opts.skip = skip.checked; };
  const edit = $('#' + prefix + 'editing');
  if (edit) edit.onchange = () => {
    opts.editing = edit.checked;
    if (!prefix && state.result?.channel_ref) {
      const q = $('#qualitySel');
      const idx = state.result.qualities.findIndex((item) => item.channel_codec === 'h264');
      if (edit.checked && idx >= 0) { opts.qualityIdx = idx; q.value = String(idx); }
      q.disabled = edit.checked && idx >= 0;
    }
  };
}

function chapterRows(res) {
  if (!res.chapters?.length) return '';
  return `<div class="chapter-panel hidden" id="chapterPanel">
    <div class="chapter-tools"><span>每章单独保存</span><button type="button" class="link-btn" id="chapterAll">全选</button><button type="button" class="link-btn" id="chapterNone">取消全选</button></div>
    <div class="chapter-list">${res.chapters.map((c, n) => `<label class="check">
      <input type="checkbox" data-chapter="${n}" checked>
      <span>${c.index} · ${esc(c.title)}</span><time>${esc(c.sections)}</time>
    </label>`).join('')}</div>
  </div>`;
}

function videoResultHtml(res) {
  const plat = findPlatform(res.extractor);
  const q = res.qualities || [];
  const qid = Math.min(state.parseOpts.qualityIdx, Math.max(0, q.length - 1));
  const opts = q.map((x, i) => `<option value="${i}" ${i === qid ? 'selected' : ''}>${esc(x.label)}</option>`).join('');
  const meta = [];
  if (res.uploader) meta.push(`<span>UP 主 ${esc(res.uploader)}</span>`);
  if (res.view_count) meta.push(`<span>播放 ${Number(res.view_count).toLocaleString('zh-CN')}</span>`);
  if (res.upload_date) meta.push(`<span>${esc(res.upload_date)}</span>`);
  meta.push(`<span>来源 ${esc(plat.name)}</span>`);
  const hasSubs = res.has_subtitles !== false;
  let mode = state.parseOpts.mode;
  if (mode === 'subs' && !hasSubs) { mode = 'video'; state.parseOpts.mode = 'video'; }
  const afmt = (state.settings.audio_format || 'mp3').toUpperCase();
  return `
  <div class="card result-card" id="videoCard">
    <div class="thumb-wrap">
      <span class="thumb-fallback">${ICON.play}</span>
      ${safeThumb(res.thumbnail) ? `<img src="${esc(safeThumb(res.thumbnail))}" data-thumb-err="1" alt="">` : ''}
    </div>
    <div class="result-info">
      <div class="badges">
        <span class="badge badge-plat">${logoImg(plat)}<span>${esc(plat.name)}</span></span>
        ${res.is_live ? '<span class="badge live">直播</span>' : ''}
        ${res.duration_text ? `<span class="badge">${esc(res.duration_text)}</span>` : ''}
      </div>
      <h2 class="result-title" title="${esc(res.title)}">${esc(res.title)}</h2>
      <div class="result-meta">${meta.join('')}</div>
      ${res.login_hint ? `<div class="login-hint"><span class="p-dot p-dot-warn"></span><span>${res.login_platform ? `未登录 ${esc(res.login_platform)}` : '未登录'} · 可解锁更高清</span><button type="button" class="link-btn" id="btnGotoLogin">一键登录</button></div>` : ''}
      <div class="opt-row">
        <div class="opt-group">
          <span class="opt-label">下载模式</span>
          <div class="seg" id="modeSeg">
            <button type="button" data-mode="video" class="${mode === 'video' ? 'active' : ''}">视频</button>
            <button type="button" data-mode="audio" class="${mode === 'audio' ? 'active' : ''}">仅音频</button>
            <button type="button" data-mode="subs" class="${mode === 'subs' ? 'active' : ''}" ${hasSubs ? '' : 'disabled title="该视频没有可用字幕"'}>仅字幕</button>
            <button type="button" data-mode="thumb" class="${mode === 'thumb' ? 'active' : ''}" ${res.has_thumbnail === false ? 'disabled title="该来源未提供独立封面下载"' : ''}>仅封面</button>
          </div>
        </div>
        <div class="opt-group ${mode === 'video' ? '' : 'hidden'}" id="qualityGroup">
          <span class="opt-label">清晰度</span>
          <select class="input" id="qualitySel">${opts}</select>
        </div>
        <div class="opt-group ${mode === 'audio' || mode === 'video' ? '' : 'hidden'}" id="sectionGroup">
          <label class="opt-label" for="sectionInput">片段 · 多段用逗号分隔</label>
          <input class="input section-input" id="sectionInput" placeholder="00:10-00:30, 01:00-01:20" value="${esc(state.parseOpts.sections || '')}" spellcheck="false">
          <span class="field-err hidden" id="sectionErr"></span>
        </div>
        <div class="opt-group ${mode === 'video' ? '' : 'hidden'}" id="subsGroup">
          <span class="opt-label">字幕</span>
          ${hasSubs
            ? `<label class="check check-tall"><input type="checkbox" id="subsChk" ${state.parseOpts.subs ? 'checked' : ''}><span>同时下载字幕</span></label>`
            : '<label class="check check-tall opt-disabled" title="该视频没有可用字幕"><input type="checkbox" disabled><span>无可用字幕</span></label>'}
        </div>
        <div class="opt-group ${mode === 'audio' ? '' : 'hidden'}" id="audioHintGroup">
          <span class="opt-label">音频格式</span>
          <div class="audio-hint">${esc(afmt)}${state.settings.embed_thumbnail !== false && res.has_thumbnail !== false ? ' · 内嵌封面' : ''}</div>
        </div>
        <div class="result-action">
          <button type="button" class="btn primary big" id="btnDownload">${res.is_live && mode === 'video' ? '录制直播' : mode === 'subs' ? '下载字幕' : mode === 'thumb' ? '下载封面' : mode === 'audio' ? '下载音频' : '下载'}</button>
        </div>
      </div>
      ${outputControls(state.parseOpts, '', res)}
      ${chapterRows(res)}
    </div>
  </div>`;
}

function parseSections(raw) {
  const s = String(raw || '').trim();
  if (!s) return { ok: true, value: '' };
  const ranges = s.split(/[,，;；\n]/).map((part) => part.trim().replace(/\s*-\s*/g, '-'));
  const seconds = (value) => {
    if (!/^\d{1,2}:[0-5]\d(?::[0-5]\d)?(?:\.\d{1,3})?$/.test(value)) return NaN;
    return value.split(':').reduce((t, n) => t * 60 + Number(n), 0);
  };
  for (const [i, range] of ranges.entries()) {
    const times = range.split('-').map(seconds);
    if (times.length !== 2 || times.some(Number.isNaN)) return { ok: false, msg: `第 ${i + 1} 段格式有误，例如 00:30-02:10` };
    if (times[0] >= times[1]) return { ok: false, msg: `第 ${i + 1} 段的结束时间必须晚于开始时间` };
  }
  return { ok: true, value: [...new Set(ranges)].join(',') };
}

function applyModeUI() {
  const res = state.result;
  if (!res) return;
  const mode = state.parseOpts.mode;
  $$('#modeSeg button').forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
  const qg = $('#qualityGroup'); if (qg) qg.classList.toggle('hidden', mode !== 'video' || (res.kind === 'video' && res.is_live));
  const media = ['audio', 'video'].includes(mode);
  const split = media && !!$('#byChapter')?.checked;
  $('#editGroup')?.classList.toggle('hidden', mode !== 'video');
  $('#chapterChoice')?.classList.toggle('hidden', !media);
  $('#chapterPanel')?.classList.toggle('hidden', !split);
  $('#sectionGroup')?.classList.toggle('hidden', !media || split || !!res.is_live);
  const subg = $('#subsGroup'); if (subg) subg.classList.toggle('hidden', mode !== 'video');
  const ah = $('#audioHintGroup'); if (ah) ah.classList.toggle('hidden', mode !== 'audio');
  if (res.kind === 'video') {
    const dl = $('#btnDownload');
    if (dl) {
      const count = split ? $$('[data-chapter]:checked').length : 0;
      dl.disabled = split && count === 0;
      dl.textContent = split ? `下载 ${count} 章` : res.live_status === 'is_upcoming' && mode === 'video' ? '预约录制' : res.is_live && mode === 'video' ? '录制直播' : mode === 'subs' ? '下载字幕' : mode === 'thumb' ? '下载封面' : mode === 'audio' ? '下载音频' : '下载';
    }
  }
}

async function fillVideoPreview(res) {
  const wrap = $('#videoCard .thumb-wrap');
  if (!wrap || !res.channel_ref || wrap.getAttribute('aria-busy') === 'true') return;
  const current = () => state.result === res && wrap.isConnected;
  const failed = () => {
    if (!current()) return;
    wrap.removeAttribute('aria-busy');
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'btn ghost sm';
    retry.textContent = '重试预览';
    retry.title = '仅重新加载预览图，不会重复提交分享链接';
    retry.onclick = () => fillVideoPreview(res);
    wrap.replaceChildren(retry);
  };
  wrap.setAttribute('aria-busy', 'true');
  const retry = wrap.querySelector('button');
  if (retry) { retry.disabled = true; retry.textContent = '加载中…'; }
  try {
    const src = await api('channel_preview', res.channel_ref);
    if (!current()) return;
    if (typeof src !== 'string' || src.length > 1024 * 1024 ||
        !/^data:image\/jpeg;base64,\/9j\/[A-Za-z0-9+/]*={0,2}$/.test(src)) return failed();
    const image = new Image();
    image.alt = '视频预览';
    image.onload = () => {
      if (!current()) return;
      wrap.removeAttribute('aria-busy');
      if (image.naturalHeight <= image.naturalWidth) return;
      const backdrop = image.cloneNode();
      backdrop.alt = '';
      backdrop.className = 'portrait-backdrop';
      image.className = 'portrait-frame';
      wrap.insertBefore(backdrop, image);
    };
    image.onerror = failed;
    wrap.replaceChildren(image);
    image.src = src;
  } catch (_) { failed(); }
}

function bindVideoEvents() {
  const res = state.result;
  fillVideoPreview(res);
  bindOutputControls(state.parseOpts);
  if ($('#byChapter')) {
    $('#byChapter').onchange = applyModeUI;
    $('#chapterPanel').onchange = applyModeUI;
    for (const id of ['chapterAll', 'chapterNone']) {
      $('#' + id).onclick = () => {
        $$('[data-chapter]').forEach((c) => { c.checked = id === 'chapterAll'; });
        applyModeUI();
      };
    }
  }
  const seg = $('#modeSeg');
  if (seg) seg.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    state.parseOpts.mode = b.dataset.mode;
    applyModeUI();
  });
  const qs = $('#qualitySel');
  if (qs) qs.onchange = () => { state.parseOpts.qualityIdx = Number(qs.value) || 0; };
  const sc = $('#subsChk');
  if (sc) sc.onchange = () => { state.parseOpts.subs = sc.checked; };
  const si = $('#sectionInput');
  if (si) {
    const validate = () => {
      const raw = si.value.trim();
      state.parseOpts.sections = raw;
      const r = parseSections(raw);
      si.classList.toggle('invalid', !r.ok);
      const err = $('#sectionErr');
      if (err) { err.textContent = r.ok ? '' : r.msg; err.classList.toggle('hidden', r.ok); }
      return r;
    };
    si.oninput = validate;
    validate();
  }
  const go = $('#btnGotoLogin');
  if (go) go.onclick = () => openLoginWizard(res.login_platform);
  const dl = $('#btnDownload');
  if (dl) dl.onclick = () => {
    if (res.live_status === 'is_upcoming' && state.parseOpts.mode === 'video') {
      $('#urlInput').value = res.url;
      showSchedule(true, res.release_timestamp);
    } else return queueDownload();
  };
  applyModeUI();
}

function playlistResultHtml(res) {
  const plat = findPlatform(res.extractor);
  const mode = state.parseOpts.mode;
  const q = res.qualities || [];
  const qid = Math.min(state.parseOpts.qualityIdx, Math.max(0, q.length - 1));
  state.parseOpts.qualityIdx = qid;
  const opts = q.map((x, i) => `<option value="${i}" ${i === qid ? 'selected' : ''}>${esc(x.label)}</option>`).join('');
  const selectedCount = state.selected.size;
  const rows = res.entries.map((e, i) => `
    <label class="pl-row">
      <input type="checkbox" data-idx="${i}" ${state.selected.has(i) ? 'checked' : ''}>
      <span class="pl-idx">${e.index || (i + 1)}</span>
      <div class="pl-thumb">${safeThumb(e.thumbnail) ? `<img src="${esc(safeThumb(e.thumbnail))}" loading="lazy" data-thumb-err="1" alt="">` : ICON.play}</div>
      <div class="pl-txt">
        <div class="pl-title" title="${esc(e.title)}">${esc(e.title)}</div>
        <div class="pl-sub">${esc([e.uploader, e.duration_text].filter(Boolean).join(' · ') || '时长未知')}</div>
      </div>
    </label>`).join('');
  return `
  <div class="card result-card playlist-card" id="playlistCard">
    <div class="pl-head">
      <div class="min-w-0">
        <div class="badges">
          <span class="badge badge-plat">${logoImg(plat)}<span>${esc(plat.name)}</span></span>
          <span class="badge">合集 / 播放列表</span>
          <span class="badge">共 ${esc(res.total || res.count)} 个${res.truncated ? ` · 可选 ${res.count} 个` : ''}</span>
          ${res.uploader ? `<span class="badge">${esc(res.uploader)}</span>` : ''}
        </div>
        <h2 class="result-title clamp-1" title="${esc(res.title)}">${esc(res.title)}</h2>
      </div>
    </div>
    <div class="opt-row">
      <div class="opt-group">
        <span class="opt-label">下载模式</span>
        <div class="seg" id="modeSeg">
          <button type="button" data-mode="video" class="${mode === 'video' ? 'active' : ''}">视频</button>
          <button type="button" data-mode="audio" class="${mode === 'audio' ? 'active' : ''}">仅音频</button>
          <button type="button" data-mode="subs" class="${mode === 'subs' ? 'active' : ''}">仅字幕</button>
          <button type="button" data-mode="thumb" class="${mode === 'thumb' ? 'active' : ''}">仅封面</button>
        </div>
      </div>
      <div class="opt-group ${mode === 'video' ? '' : 'hidden'}" id="qualityGroup">
        <span class="opt-label">清晰度</span>
        <select class="input" id="qualitySel">${opts}</select>
      </div>
      <div class="opt-group ${mode === 'video' ? '' : 'hidden'}" id="subsGroup">
        <span class="opt-label">字幕</span>
        <label class="check check-tall"><input type="checkbox" id="subsChk" ${state.parseOpts.subs ? 'checked' : ''}><span>同时下载字幕</span></label>
      </div>
      <div class="result-action">
        <button type="button" class="btn ghost sm" id="btnSelAll">全选</button>
        <button type="button" class="btn ghost sm" id="btnSelNone">取消全选</button>
        <input class="input pl-range" id="plRange" placeholder="101-120,125" spellcheck="false" aria-label="按序号区间选择" title="可选第 100 集以后的内容，每次最多 200 集">
        <button type="button" class="btn ghost sm" id="btnRangeSel">选取区间</button>
        <button type="button" class="btn primary big" id="btnDownload" ${selectedCount ? '' : 'disabled'}>下载所选 (${selectedCount})</button>
      </div>
    </div>
    ${outputControls(state.parseOpts)}
    ${res.more || res.range ? `<div class="playlist-pages">
      <span>选择范围会替换当前选集，每次最多 200 集</span>
      ${res.range ? '<button class="link-btn" type="button" id="plFirst">返回前 100 集</button>' : ''}
      ${res.more ? '<button class="link-btn" type="button" id="plNext">下一批</button>' : ''}
    </div>` : ''}
    <div class="pl-list" id="plList">${rows}</div>
  </div>`;
}

function bindPlaylistEvents() {
  bindOutputControls(state.parseOpts);
  const opts = state.parseOpts;
  let rangeToken = null;
  const seg = $('#modeSeg');
  if (seg) seg.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    state.parseOpts.mode = b.dataset.mode;
    applyModeUI();
  });
  const qs = $('#qualitySel');
  if (qs) qs.onchange = () => { state.parseOpts.qualityIdx = Number(qs.value) || 0; };
  const sc = $('#subsChk');
  if (sc) sc.onchange = () => { state.parseOpts.subs = sc.checked; };
  const updateDownloadBtn = () => {
    const btn = $('#btnDownload');
    if (!btn) return;
    btn.textContent = `下载所选 (${state.selected.size})`;
    if (opts.rangeDirty) btn.textContent = '请先选取区间';
    btn.disabled = !!rangeToken || opts.rangeDirty || opts.submitting || state.selected.size === 0;
  };
  const list = $('#plList');
  if (list) list.addEventListener('change', (e) => {
    const cb = e.target.closest('input[type=checkbox][data-idx]');
    if (!cb) return;
    const idx = Number(cb.dataset.idx);
    if (cb.checked) state.selected.add(idx); else state.selected.delete(idx);
    updateDownloadBtn();
  });
  const all = $('#btnSelAll'); if (all) all.onclick = () => {
    if (!state.result) return;
    state.result.entries.forEach((_, i) => state.selected.add(i));
    $$('#plList input[type=checkbox]').forEach((cb) => { cb.checked = true; });
    updateDownloadBtn();
  };
  const none = $('#btnSelNone'); if (none) none.onclick = () => {
    state.selected.clear();
    $$('#plList input[type=checkbox]').forEach((cb) => { cb.checked = false; });
    updateDownloadBtn();
  };
  const rangeBtn = $('#btnRangeSel');
  const fetchRange = async (raw) => {
    const before = state.result;
    if (!before?.url || rangeBtn.disabled) return;
    const token = 'range-' + Date.now() + '-' + Math.random().toString(36).slice(2);
    rangeToken = token;
    state.selected.clear();
    $$('#plList input[type=checkbox]').forEach((box) => { box.checked = false; });
    const btn = $('#btnDownload');
    rangeBtn.disabled = btn.disabled = true;
    rangeBtn.textContent = '加载中…';
    try {
      const result = await api('parse_url', before.url, token, raw);
      if (rangeToken !== token || state.result !== before || !rangeBtn.isConnected) return;
      const wanted = raw ? raw.replace(/\s*-\s*/g, '-').split(/[,，\s]+/).filter(Boolean).map((part) => part.split('-').map(Number)) : [];
      const matches = !wanted.length || result?.entries?.every((entry) =>
        wanted.some(([a, b = a]) => entry.index >= Math.min(a, b) && entry.index <= Math.max(a, b)));
      if (!result?.ok || result.kind !== 'playlist' || !matches) {
        state.selected.clear();
        $$('#plList input[type=checkbox]').forEach((box) => { box.checked = false; });
        toast(result?.error || '未返回指定集数，请核对序号后重试', 'warn');
        return;
      }
      if (before.total > result.total) {
        result.total = before.total;
        result.more = result.entries.every((e) => e.index < result.total);
        result.truncated = result.total > result.count;
      }
      opts.rangeDirty = false;
      state.result = result;
      state.selected = new Set(result.entries.map((_, i) => i));
      renderResult();
    } catch (_) {
      if (rangeToken === token && rangeBtn.isConnected) toast('加载选集失败，请重试', 'err');
    } finally {
      if (rangeToken === token && rangeBtn.isConnected) {
        rangeToken = null;
        rangeBtn.disabled = false;
        rangeBtn.textContent = '选取区间';
        updateDownloadBtn();
      }
    }
  };
  const next = $('#plNext');
  if (next) next.onclick = () => {
    const last = Math.max(...state.result.entries.map((entry) => entry.index));
    return fetchRange(`${last + 1}-${last + 100}`);
  };
  const first = $('#plFirst');
  if (first) first.onclick = () => fetchRange('');
  $('#plRange').oninput = () => {
    if (rangeToken) {
      api('cancel_parse', rangeToken).catch(() => {});
      rangeToken = null;
      rangeBtn.disabled = false;
      rangeBtn.textContent = '选取区间';
    }
    opts.rangeDirty = !!$('#plRange').value.trim();
    updateDownloadBtn();
  };
  $('#plRange').onkeydown = (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); rangeBtn.click(); }
  };
  if (rangeBtn) rangeBtn.onclick = () => {
    if (!state.result || !state.result.entries) return;
    const raw = (($('#plRange') || {}).value || '').trim();
    if (!raw) return;
    const ranges = raw.replace(/\s*-\s*/g, '-').split(/[,，\s]+/).filter(Boolean)
      .map((part) => part.match(/^(\d+)(?:-(\d+))?$/));
    if (!ranges.length || ranges.some((r) => !r)) {
      toast('区间格式示例：1-10,15', 'warn');
      return;
    }
    if (state.result.url && (state.result.range || ranges.some(([, a, b = a]) => Math.max(a, b) > 100))) {
      return fetchRange(raw);
    }
    const sel = new Set();
    // Missing/private entries leave gaps. Match the number printed on each row.
    state.result.entries.forEach((entry, i) => {
      const n = entry.index || (i + 1);
      if (ranges.some(([, a, b = a]) => n >= Math.min(a, b) && n <= Math.max(a, b))) sel.add(i);
    });
    if (!sel.size) toast('该区间没有可下载的条目，请核对列表中的序号', 'warn');
    opts.rangeDirty = false;
    state.selected = sel;
    $$('#plList input[type=checkbox]').forEach((cb) => { cb.checked = sel.has(Number(cb.dataset.idx)); });
    updateDownloadBtn();
  };
  const dl = $('#btnDownload'); if (dl) dl.onclick = () => queueDownload();
}

function queueSummary(r, total) {
  const skipped = Number(r.skipped_existing || 0);
  const count = Array.isArray(r.ids) ? r.ids.length : total - skipped;
  if (count > 0 && (state.jobFilter !== 'all' || state.jobQuery)) {
    state.jobFilter = 'all';
    state.jobQuery = '';
    $('#jobSearch').value = '';
    renderJobs();
  }
  if (r.warning) { toast(r.warning, 'warn'); return; }
  const notice = skipped ? `已跳过 ${skipped} 个重复任务` : '';
  toast([count ? `已加入下载队列（${count} 个任务）` : '', notice].filter(Boolean).join('，'), count ? 'ok' : 'info');
}

async function queueDownload() {
  const res = state.result;
  if (!res) return;
  const opts = state.parseOpts;
  if (opts.submitting || opts.rangeDirty || $('#btnRangeSel')?.disabled) return;
  const mode = state.parseOpts.mode;
  const subs = mode === 'video' && state.parseOpts.subs;
  const q = (res.qualities && res.qualities[state.parseOpts.qualityIdx]) || (res.qualities && res.qualities[0]) || { selector: 'bv*+ba/b', label: '最佳画质' };
  const audioLabel = '音频 · ' + (state.settings.audio_format || 'mp3').toUpperCase();
  let sections = '';
  const split = $('#byChapter')?.checked && ['video', 'audio'].includes(mode);
  if (!split && !res.is_live && res.kind === 'video' && (mode === 'video' || mode === 'audio')) {
    const rawSec = String(state.parseOpts.sections || '').trim();
    if (rawSec) {
      const sec = parseSections(rawSec);
      if (!sec.ok) { toast(sec.msg, 'warn'); return; }
      sections = sec.value;
    }
  }
  if (res.kind === 'video' && mode === 'subs' && res.has_subtitles === false) {
    toast('该视频没有可用字幕', 'warn');
    return;
  }
  const hasSubs = res.has_subtitles !== false;
  const editing = mode === 'video' && !res.is_live && !!state.parseOpts.editing;
  const qualityLabel = mode === 'audio' ? audioLabel : mode === 'subs' ? '仅字幕' : mode === 'thumb' ? '仅封面'
    : editing ? `剪辑优先 · ${q.height ? q.height + 'p · ' : ''}MP4` : q.label;
  const output = { skip_existing: state.parseOpts.skip !== false, editing, height: q.height || 0 };
  const items = [];
  if (res.kind === 'video') {
    const parts = split ? $$('[data-chapter]:checked').map((c) => res.chapters[Number(c.dataset.chapter)])
      : sections.split(',').map((section) => ({ sections: section }));
    if (!parts.length) { toast('请勾选要下载的章节', 'warn'); return; }
    for (const p of parts) {
      const chapter = p.index ? `${String(p.index).padStart(2, '0')} ${p.title}` : '';
      items.push({
        ...output, url: res.url, title: chapter ? chapter + ' · ' + res.title : res.title,
        uploader: res.uploader, thumbnail: res.thumbnail, media_id: res.media_id, chapter,
        channel_ref: res.channel_ref, channel_codec: q.channel_codec, note_ref: res.note_ref, mode, selector: q.selector,
        quality_label: qualityLabel + (p.sections ? ' · ' + p.sections : ''),
        subtitles: subs && hasSubs, has_subtitles: hasSubs, sections: p.sections, extractor: res.extractor,
        is_live: !!res.is_live, expected_bytes: mode === 'video' && !p.sections ? q.size || 0 : 0,
      });
    }
  } else {
    const sel = Array.from(state.selected).sort((a, b) => a - b);
    if (!sel.length) { toast('请先勾选要下载的视频', 'warn'); return; }
    sel.forEach((i) => {
      const e = res.entries[i];
      if (!e) return;
      items.push({
        url: e.url, title: e.title, uploader: e.uploader, thumbnail: e.thumbnail,
        ...output, media_id: e.media_id, mode, selector: q.selector, quality_label: qualityLabel,
        subtitles: subs, has_subtitles: e.has_subtitles !== false, sections: '', extractor: e.extractor || res.extractor,
      });
    });
  }
  const btn = $('#btnDownload');
  opts.submitting = true;
  if (btn) btn.disabled = true;
  try {
    const r = await api('start_downloads', items);
    if (r && r.ok) {
      queueSummary(r, items.length);
      pollOnce();
      setTimeout(() => { const jl = $('#jobList'); if (jl && jl.scrollIntoView) jl.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }, 120);
    } else {
      toast((r && r.error) || '加入下载队列失败', 'err');
    }
  } catch (e) {
    toast('加入下载队列失败：' + e, 'err');
  } finally {
    opts.submitting = false;
    if (btn?.isConnected && res === state.result) {
      if (res.kind === 'playlist') btn.disabled = !!opts.rangeDirty || $('#btnRangeSel').disabled || state.selected.size === 0;
      else applyModeUI();
    }
  }
}

/* ============================================================
   jobs
   ============================================================ */
let pollSequence = 0;
let latestPoll = 0;
async function pollOnce() {
  if (!state.boot) return;
  const request = ++pollSequence;
  try {
    const snap = await api('poll');
    if (request < latestPoll) return;
    latestPoll = request;
    if (typeof snap?.floating_enabled === 'boolean' && !pendingSaves.has('floating_enabled')
        && snap.floating_enabled !== state.settings.floating_enabled) {
      state.settings.floating_enabled = snap.floating_enabled;
      renderEdgeSwitch();
    }
    const jobs = (snap && snap.jobs) || [];
    const json = JSON.stringify(jobs);
    if (json !== state.jobsJson) {
      const prev = state.prevStatus;
      const next = {};
      jobs.forEach((j) => {
        const eff = (j.status === 'error' && j.retrying) ? 'retrying' : j.status;
        next[j.id] = eff;
        const before = prev[j.id];
        if (before && before !== eff) {
          if (eff === 'done') {
            const t = String(j.title || '');
            toast('下载完成：' + (t.length > 26 ? t.slice(0, 26) + '…' : t), 'ok');
          } else if (eff === 'error') {
            toast('下载失败：' + (j.error || '未知错误'), 'err');
          }
        }
      });
      state.prevStatus = next;
      state.jobs = jobs;
      state.jobsJson = json;
      const active = jobs.filter((j) => j.status === 'running');
      if (active.length) {
        state.totalSpeeds.push(active.reduce((sum, j) => sum + parseSpeedText(j.speed), 0));
        if (state.totalSpeeds.length > 36) state.totalSpeeds.shift();
      } else state.totalSpeeds.length = 0;
      const hist = state.speedHist || (state.speedHist = {});
      jobs.forEach((j) => {
        if (j.status === 'running') {
          const arr = hist[j.id] || (hist[j.id] = []);
          arr.push(parseSpeedText(j.speed));
          if (arr.length > 30) arr.shift();
        } else if (hist[j.id]) {
          delete hist[j.id];
        }
      });
      renderJobs();
    }
  } catch (e) { /* transient */ }
}

const canBulk = {
  pause_all: (j) => ['running', 'queued'].includes(j.status) || j.retrying,
  resume_all: (j) => j.status === 'paused',
  retry_failed: (j) => j.status === 'error' && !j.retrying && j.error_action !== 'channel',
  clear_failed: (j) => j.status === 'error' && !j.retrying,
  clear_canceled: (j) => j.status === 'canceled',
  clear_finished: (j) => j.status === 'done',
};
function updateBulkButtons(shown) {
  const settling = state.pausingAll || shown.some((j) => j.pausing);
  $$('.jobs-bulk [data-bulk]').forEach((b) => {
    const count = shown.filter(canBulk[b.dataset.bulk]).length;
    b.disabled = !count || (settling && ['pause_all', 'resume_all'].includes(b.dataset.bulk));
    if (b.dataset.bulk === 'pause_all') b.textContent = settling ? '暂停中…' : '暂停下载';
    b.title = count ? `仅处理当前列表中符合条件的 ${count} 个任务` : '当前列表没有符合条件的任务';
  });
}

function cardStructSig(job) {
  const st = job.status || '';
  const nonRunStage = st === 'running' ? '' : (job.stage || '');
  return [
    job.id || '',
    st,
    job.retrying ? '1' : '0',
    job.is_live ? '1' : '0',
    job.wait_live && job.stage === '等待开播…' ? 'waiting' : '',
    job.error_action || '',
    job.detail ? '1' : '0',
    job.error || '',
    job.filepath || '',
    job.title || '',
    job.quality_label || '',
    job.uploader || '',
    job.extractor || '',
    job.thumbnail || '',
    nonRunStage,
  ].join('|');
}

function jobSubText(job) {
  const st = job.status;
  let sub = [job.quality_label, job.uploader].filter(Boolean).join(' · ');
  if (st === 'running') sub = [sub, job.stage || (job.is_live ? '正在录制直播…' : '下载中…')].filter(Boolean).join(' · ');
  else if (st === 'queued') sub = [sub, job.wait_live && job.stage || '排队中'].filter(Boolean).join(' · ');
  else if (st === 'paused') sub = [sub, job.stage || '已暂停（可点击继续续传）'].filter(Boolean).join(' · ');
  else if (st === 'done') sub = [sub, job.stage || '已完成'].filter(Boolean).join(' · ');
  else if (st === 'canceled') sub = [sub, job.stage || '已取消'].filter(Boolean).join(' · ');
  return sub;
}

function jobMetaHtml(job) {
  const st = job.status;
  const meta = [];
  if (st === 'running') {
    if (job.speed) meta.push(`<span>速度 ${esc(job.speed)}${sparkHtml((state.speedHist || {})[job.id] || [])}</span>`);
    if (job.eta) meta.push(`<span>剩余 ${esc(job.eta)}</span>`);
    if (job.total) meta.push(`<span>${humanBytes(job.downloaded || 0)} / ${humanBytes(job.total)}</span>`);
    else if (job.downloaded) meta.push(`<span>已下载 ${humanBytes(job.downloaded)}</span>`);
  } else if (st === 'done') {
    const base = job.filepath ? String(job.filepath).split(/[\\/]/).pop() : '';
    meta.push(`<span title="${esc(job.filepath || '')}">${base ? '已保存：' + esc(base) : '未记录文件路径，请查看下载目录'}</span>`);
  } else if (st === 'error') {
    const errText = job.error || '下载失败';
    if (job.stage) meta.push(`<span>${esc(errText)} · ${esc(job.stage)}</span>`);
    else meta.push(`<span>${esc(errText)}</span>`);
  } else if (st === 'queued') {
    meta.push(job.wait_live && job.scheduled_at > Date.now() / 1000 ? '<span>预约尚未到时，未占用下载通道</span>' : '<span>等待空闲下载通道…</span>');
  }
  return meta.join('');
}

function patchRunningCard(card, job) {
  const pct = Math.max(0, Math.min(100, Number(job.percent) || 0));
  const pctEl = card.querySelector('.job-pct');
  if (pctEl) pctEl.textContent = job.wait_live && job.stage === '等待开播…' ? '等待中' : job.is_live && pct <= 0 ? '录制中' : (pct.toFixed(0) + '%');
  const subEl = card.querySelector('.job-sub');
  if (subEl) subEl.textContent = jobSubText(job);
  const barEl = card.querySelector('.bar-fill');
  if (barEl) {
    barEl.dataset.barPct = String(pct);
    barEl.style.width = pct + '%';
  }
  const metaEl = card.querySelector('.job-meta');
  if (metaEl) {
    metaEl.innerHTML = jobMetaHtml(job);
    applyDynamicStyles(metaEl);
  }
}

const taskGroups = {
  active: '进行中', done: '已完成', failed: '失败',
};
function taskGroup(job) {
  if (job.status === 'done') return 'done';
  if (job.status === 'canceled') return 'canceled';
  if (job.status === 'error' && !job.retrying) return 'failed';
  return 'active';
}

function renderOverview(jobs) {
  const counts = { all: jobs.length, active: 0, done: 0, failed: 0, canceled: 0 };
  let running = 0, rate = 0;
  for (const job of jobs) {
    counts[taskGroup(job)]++;
    if (job.status === 'running') { running++; rate += parseSpeedText(job.speed); }
  }
  for (const btn of $$('#jobFilterSeg button')) {
    const badge = btn.querySelector('.nav-side');
    const count = String(counts[btn.dataset.jfilter]);
    if (badge.textContent !== count) badge.textContent = count;
    btn.setAttribute('aria-pressed', String(btn.dataset.jfilter === state.jobFilter));
  }
  const [value, unit] = (humanBytes(rate) || '0 KB').split(' ');
  $('#speedValue').textContent = value;
  $('#speedUnit').textContent = unit + '/s';
  $('#speedCaption').textContent = running ? '实时总速率' : (counts.active ? `${counts.active} 个任务尚未完成` : '当前没有下载任务');
  const status = $('#jobSummary');
  status.textContent = running ? `${running} 个下载中` : counts.active ? '等待中' : '空闲';
  status.classList.toggle('busy', running > 0);
  // Idle dots are a static download glyph. Only polled samples form the live graph.
  const chart = $('#speedDots');
  const samples = state.totalSpeeds;
  const key = running ? 'speed:' + samples.join(',') : 'idle';
  if (chart.dataset.chart === key) return;
  chart.dataset.chart = key;
  const max = Math.max(1, ...samples);
  const idleHeights = [1, 2, 4, 2, 3, 2, 1, 3, 2, 2, 3, 1, 2];
  let dots = '';
  for (let x = 0; x < 36; x++) {
    const sample = samples[x - 36 + samples.length] || 0;
    const height = Math.round(5 * sample / max);
    const dx = Math.abs(x - 17.5);
    const idleHeight = idleHeights[Math.min(x, 35 - x)] || 0;
    for (let y = 0; y < 5; y++) {
      const highlight = running ? y < height && x >= 30 : dx < 1 || (dx < 4 && Math.floor(dx) === y);
      if (highlight || (running ? y < Math.max(1, height) : y < idleHeight)) {
        dots += `<circle cx="${x * 8 + 4}" cy="${33 - 7.5 * y}" r="1.85" class="${highlight ? 'lit' : 'base'}"/>`;
      }
    }
  }
  chart.innerHTML = dots;
}

function boardColumns(jobs) {
  const lanes = { active: [], done: [], failed: [] };
  for (const job of jobs) {
    const group = taskGroup(job);
    lanes[group === 'canceled' ? 'failed' : group].push(job);
  }
  return lanes;
}

function boardHtml(lanes) {
  const hints = { active: '暂无进行中的任务', done: '暂无已完成的任务', failed: '暂无失败的任务' };
  return Object.entries(lanes).map(([key, items]) => {
    const name = key === 'failed' && items.some((j) => j.status === 'canceled') ? '失败与取消' : taskGroups[key];
    const icon = $('#jobFilterSeg [data-jfilter="' + key + '"] svg').outerHTML;
    return `<section class="lane" data-lane="${key}">
      <h3>${icon}${name}<span class="count">${items.length}</span></h3>
      ${items.length ? items.map(jobHtml).join('') : `<div class="lane-empty">${hints[key]}</div>`}
    </section>`;
  }).join('');
}

function visibleJobs() {
  const filter = state.jobFilter || 'all';
  const query = String(state.jobQuery || '').trim().toLowerCase();
  return (state.jobs || []).filter((x) => {
    if (filter !== 'all' && filter !== taskGroup(x)) return false;
    if (!query) return true;
    const hay = [x.title, x.uploader, x.filepath, x.quality_label, x.extractor].filter(Boolean).join(' ').toLowerCase();
    return hay.includes(query);
  });
}

function renderJobs() {
  const box = $('#jobList');
  if (!box) return;
  const jobs = state.jobs || [];
  const filter = state.jobFilter || 'all';
  const query = String(state.jobQuery || '').trim();
  const shown = visibleJobs();
  const countEl = $('#jobCount');
  if (countEl) {
    const filtered = filter !== 'all' || !!query;
    countEl.textContent = String(filtered ? shown.length : jobs.length);
    countEl.title = filtered ? `当前显示 ${shown.length} 个 · 共 ${jobs.length} 个` : `共 ${jobs.length} 个任务`;
  }
  renderOverview(jobs);
  updateBulkButtons(shown);
  const board = state.jobView === 'board' && filter === 'all';
  const taskView = board ? 'board' : filter;
  if (box.dataset.taskView !== taskView) box.dataset.taskView = taskView;
  const layoutChanged = box.classList.contains('board') !== board;
  box.classList.toggle('board', board);
  $$('[data-view]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === (board ? 'board' : 'list'))));
  const reset = $('#resetJobFilter');
  reset.classList.toggle('hidden', filter === 'all');
  reset.textContent = filter === 'all' ? '' : taskGroups[filter] + ' ×';
  if (!shown.length && (!board || query)) {
    box.innerHTML = `<div class="empty-inline">${query ? `没有找到包含「${esc(state.jobQuery)}」的任务` : (!jobs.length ? '粘贴链接并解析后，在这里查看下载任务。' : '当前筛选下没有任务')}</div>`;
    return;
  }
  const lanes = board ? boardColumns(shown) : null;
  const ordered = board ? Object.values(lanes).flat() : shown;
  // Progress updates keep the existing media elements, focus and open details.
  const existingCards = $$('.job-card', box);
  if (!layoutChanged && existingCards.length === ordered.length && (ordered.length || box.querySelector('.lane'))) {
    let sameStructure = true;
    for (let i = 0; i < ordered.length; i++) {
      if (existingCards[i].dataset.id !== ordered[i].id || existingCards[i].dataset.structSig !== cardStructSig(ordered[i])) {
        sameStructure = false;
        break;
      }
    }
    if (sameStructure) {
      for (let i = 0; i < ordered.length; i++) {
        if (ordered[i].status === 'running') patchRunningCard(existingCards[i], ordered[i]);
      }
      return;
    }
  }

  const openDetails = new Set();
  $$('#jobList .job-detail[open]').forEach((d) => {
    const card = d.closest('.job-card');
    if (card && card.dataset.id) openDetails.add(card.dataset.id);
  });
  let focusInfo = null;
  const ae = document.activeElement;
  if (ae && box.contains(ae)) {
    if (ae.dataset && ae.dataset.jobAction && ae.dataset.id) {
      focusInfo = { type: 'action', id: ae.dataset.id, action: ae.dataset.jobAction };
    } else {
      const sum = ae.closest ? ae.closest('.job-detail > summary') : null;
      const card = sum ? sum.closest('.job-card') : null;
      if (sum && card && card.dataset && card.dataset.id) {
        focusInfo = { type: 'summary', id: card.dataset.id };
      }
    }
  }
  box.innerHTML = board ? boardHtml(lanes) : shown.map(jobHtml).join('');
  applyDynamicStyles(box);
  openDetails.forEach((jid) => {
    const card = $$('#jobList .job-card').find((c) => c.dataset.id === jid);
    if (!card) return;
    const d = card.querySelector('.job-detail');
    if (d) d.open = true;
  });
  if (focusInfo) {
    let target = null;
    if (focusInfo.type === 'action') {
      target = $$('#jobList [data-job-action]').find((b) => b.dataset.id === focusInfo.id && b.dataset.jobAction === focusInfo.action);
    } else if (focusInfo.type === 'summary') {
      const card = $$('#jobList .job-card').find((c) => c.dataset.id === focusInfo.id);
      if (card) target = card.querySelector('.job-detail > summary');
    }
    if (target) { try { target.focus({ preventScroll: true }); } catch (_) { /* ignore */ } }
  }
}

function jobHtml(job) {
  const st = job.status;
  const retrying = st === 'error' && (job.retrying ?? (job.stage || '').includes('秒后自动重试'));
  const pct = Math.max(0, Math.min(100, Number(job.percent) || 0));
  let pctText = '—';
  if (st === 'running') pctText = job.wait_live && job.stage === '等待开播…' ? '等待中' : job.is_live && pct <= 0 ? '录制中' : (pct.toFixed(0) + '%');
  else if (st === 'done') pctText = '100%';
  else if (st === 'queued') pctText = job.wait_live && job.scheduled_at ? '已预约' : '…';
  else if (st === 'paused') pctText = '暂停';
  else if (st === 'error') pctText = retrying ? '重试中' : '失败';
  else if (st === 'canceled') pctText = '已取消';
  const sub = jobSubText(job);
  const metaHtml = jobMetaHtml(job);

  const actions = [];
  if (st === 'running' && job.wait_live && job.stage === '等待开播…') {
    actions.push(`<button type="button" class="btn ghost sm danger" data-job-action="cancel" data-id="${esc(job.id)}">取消等待</button>`);
  } else if (st === 'running' && job.is_live) {
    actions.push(`<button type="button" class="btn primary sm" data-job-action="stop_live" data-id="${esc(job.id)}">停止并保存</button>`);
    actions.push(`<button type="button" class="btn ghost sm danger" data-job-action="cancel" data-id="${esc(job.id)}">取消</button>`);
  } else if (st === 'running' || st === 'queued') {
    actions.push(`<button type="button" class="btn ghost sm" data-job-action="pause" data-id="${esc(job.id)}">暂停</button>`);
    actions.push(`<button type="button" class="btn ghost sm danger" data-job-action="cancel" data-id="${esc(job.id)}">取消</button>`);
  }
  if (st === 'paused') {
    actions.push(`<button type="button" class="btn primary sm" data-job-action="resume" data-id="${esc(job.id)}">继续</button>`);
    actions.push(`<button type="button" class="btn ghost sm" data-job-action="dismiss" data-id="${esc(job.id)}">移除</button>`);
  }
  if (st === 'done') {
    if (job.filepath) {
      const label = job.mode === 'thumb' ? '打开封面' : job.mode === 'subs' ? '打开字幕' : '播放';
      actions.push(`<button type="button" class="btn primary sm" data-job-action="play" data-id="${esc(job.id)}" data-path="${esc(job.filepath)}">${label}</button>`);
    }
    actions.push(`<button type="button" class="btn ghost sm" data-job-action="reveal" data-id="${esc(job.id)}" data-path="${esc(job.filepath || '')}">打开文件夹</button>`);
  }
  if (st === 'error') {
    if (retrying) {
      actions.push(`<button type="button" class="btn ghost sm danger" data-job-action="cancel" data-id="${esc(job.id)}">停止重试</button>`);
    }
    if (job.error_action === 'xhs') actions.push(`<button type="button" class="btn ghost sm" data-job-action="replace-link" data-id="${esc(job.id)}">重贴链接</button>`);
    else if (job.error_action === 'douyin') actions.push(`<button type="button" class="btn ghost sm" data-job-action="login-douyin" data-id="${esc(job.id)}">登录抖音</button>`);
    else if (job.error_action === 'login') actions.push(`<button type="button" class="btn ghost sm" data-job-action="login" data-id="${esc(job.id)}">去登录</button>`);
    else if (job.error_action === 'output') actions.push(`<button type="button" class="btn ghost sm" data-job-action="settings" data-focus="output" data-id="${esc(job.id)}">更改保存位置</button>`);
    else if (job.error_action === 'settings') actions.push(`<button type="button" class="btn ghost sm" data-job-action="settings" data-id="${esc(job.id)}">去设置</button>`);
    else if (job.error_action === 'proxy') actions.push(`<button type="button" class="btn ghost sm" data-job-action="settings" data-focus="proxy" data-id="${esc(job.id)}">去设置代理</button>`);
    if (job.error_action === 'channel' || job.error_action === 'douyin') actions.push(`<button type="button" class="btn primary sm" data-job-action="reparse" data-id="${esc(job.id)}">重新解析</button>`);
    else actions.push(`<button type="button" class="btn primary sm" data-job-action="resume" data-id="${esc(job.id)}">重试</button>`);
  }
  if (st === 'done' || st === 'error' || st === 'canceled') {
    actions.push(`<button type="button" class="btn ghost sm" data-job-action="dismiss" data-id="${esc(job.id)}">移除</button>`);
  }
  const detail = (st === 'error' && job.detail)
    ? detailBlockHtml('job-detail', '查看技术详情', job.detail)
    : '';
  const barPct = st === 'done' ? 100 : (st === 'running' || st === 'paused') ? pct : 0;
  const sig = cardStructSig(job);
  const source = job.extractor && state.boot?.platforms?.groups ? findPlatform(job.extractor).name : '';
  const origin = source || ({ audio: '音频', subs: '字幕', thumb: '封面' })[job.mode] || (job.is_live ? '直播' : '视频');
  return `
  <div class="job-card ${esc(st)}${retrying ? ' retrying' : ''}" data-id="${esc(job.id)}" data-struct-sig="${esc(sig)}">
    <div class="job-thumb">${safeThumb(job.thumbnail) ? `<img src="${esc(safeThumb(job.thumbnail))}" loading="lazy" data-thumb-err="1" alt="">` : ICON.play}</div>
    <div class="job-main">
      <div class="job-top">
        <span class="job-origin">${ICON.link}${esc(origin)}</span>
        <div class="job-title" title="${esc(job.title)}">${esc(job.title)}</div>
        <div class="job-pct">${pctText}</div>
      </div>
      <div class="job-sub">${esc(sub)}</div>
      <div class="bar"><div class="bar-fill" data-bar-pct="${barPct}"></div></div>
      <div class="job-meta">${metaHtml}</div>
      ${detail}
    </div>
    <div class="job-actions">${actions.join('')}</div>
  </div>`;
}

function bindDownload() {
  $('#btnParse').onclick = () => doParse($('#btnParse').dataset.share || '');
  $('#urlInput').addEventListener('input', syncUrlField);
  $('#btnSchedule').onclick = () => showSchedule($('#liveSchedule').classList.contains('hidden'));
  $('#btnScheduleClose').onclick = () => showSchedule(false);
  $('#btnScheduleGo').onclick = scheduleLive;
  syncUrlField();
  $('#urlInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing && !e.repeat) {
      e.preventDefault();
      doParse(channelShare(e.currentTarget.value));
    }
  });
  const cp = $('#btnCancelParse'); if (cp) cp.onclick = () => cancelParse();
  $('#btnPaste').onclick = async () => {
    try {
      let t = '';
      if (navigator.clipboard && typeof navigator.clipboard.readText === 'function') {
        try { t = await navigator.clipboard.readText(); } catch (_) { t = ''; }
      }
      if (!t || !t.trim()) {
        try {
          const r = await api('clipboard_read', true);
          t = String((r && r.text) || '');
        } catch (_) { /* fallback below */ }
      }
      const trimmed = String(t || '').trim();
      if (!trimmed) {
        toast('剪贴板是空的', 'warn');
        return;
      }
      const links = extractLocalSupportedLinks(trimmed);
      if (links.length >= 2) {
        setUrlMode('batch');
        const ta = $('#urlBatch');
        if (ta) { ta.value = trimmed; ta.focus(); }
        toast(`检测到 ${links.length} 条视频链接，已切换到批量模式并开始解析`, 'ok');
        runBatchFromText(trimmed);
        return;
      }
      const singleVal = links.length === 1 ? links[0] : trimmed.replace(/[\r\n]+/g, ' ').trim();
      $('#urlInput').value = singleVal;
      syncUrlField();
      $('#urlInput').focus();
      const pb = $('#btnPaste');
      if (pb) { pb.textContent = '已粘贴'; setTimeout(() => { pb.textContent = '粘贴'; }, 1100); }
    } catch (e) {
      $('#urlInput').focus();
      toast('请按 Ctrl+V 粘贴链接', 'warn');
    }
  };
  $('#btnOpenOut').onclick = () => api('open_output_dir');
  $('#btnTheme').onclick = async () => {
    const next = state.settings.theme === 'dark' ? 'light' : 'dark';
    await setSetting('theme', next, { silent: true });
  };
  const jl = $('#jobList');
  if (jl && !jl._boundJobClick) {
    jl._boundJobClick = true;
    jl.addEventListener('click', async (ev) => {
    const btn = ev.target.closest('[data-job-action]');
    if (!btn) return;
    const id = btn.dataset.id;
    const action = btn.dataset.jobAction;
    try {
      if (action === 'cancel') {
        const r = await api('cancel_job', id);
        if (r && typeof r === 'object' && r.ok === false) toast(r.message || r.error || '取消任务失败', 'err');
      } else if (action === 'pause') {
        const r = await api('pause_job', id);
        if (r && typeof r === 'object' && r.ok === false) toast(r.message || r.error || '暂停任务失败', 'err');
      } else if (action === 'stop_live') {
        const r = await api('stop_live_job', id);
        if (r && typeof r === 'object' && r.ok === false) toast(r.message || r.error || '停止直播录制失败', 'err');
        else toast('正在停止直播录制并保存已录内容…', 'info');
      } else if (action === 'resume') {
        const r = await api('resume_job', id);
        if (r && typeof r === 'object' && r.ok === false) toast(r.message || r.error || '继续任务失败', 'err');
      } else if (action === 'dismiss') {
        const r = await api('dismiss_job', id);
        if (r && typeof r === 'object' && r.ok === false) toast(r.message || r.error || '移除任务失败', 'err');
      } else if (action === 'play') {
        const res = await api('open_file', btn.dataset.path || '');
        if (!res || res.ok === false) {
          toast((res && res.message) || '无法打开文件，请使用「打开文件夹」查看', 'warn');
        }
      } else if (action === 'reveal') {
        const res = await api('reveal_file', btn.dataset.path || '');
        if (res === false || (res && typeof res === 'object' && res.ok === false)) {
          toast((res && res.message) || '原文件已不存在或已被移动，已为你打开下载目录', 'warn');
        }
      } else if (action === 'replace-link') {
        focusShareInput();
      } else if (action === 'reparse') {
        const job = state.jobs.find((j) => j.id === id);
        if (job && (channelShare(job.url) || job.error_action === 'douyin')) {
          setUrlMode('single'); $('#urlInput').value = job.url;
          await doParse(channelShare(job.url));
          $('#singleRow').scrollIntoView?.({ block: 'center' });
        }
      } else if (action === 'login-douyin') {
        openLoginWizard('抖音');
      } else if (action === 'login') {
        openLoginWizard();
      } else if (action === 'settings') {
        switchPage('settings');
        const focusId = btn.dataset.focus === 'proxy' ? '#setProxy' : (btn.dataset.focus === 'output' ? '#setOutputDir' : '');
        if (focusId) setTimeout(() => { const el = $(focusId); if (el) { el.scrollIntoView({ block: 'center' }); try { el.focus(); } catch (_) {} } }, 120);
      }
    } catch (e) {
      toast('操作失败：' + e, 'err');
    }
    pollOnce();
    });
  }
}

/* ============================================================
   settings
   ============================================================ */
const pendingSaves = new Map();
async function setSetting(key, value, opts = {}) {
  // Different controls may finish in any order. Serialize edits to the same key only.
  const queue = pendingSaves.get(key) || { confirmed: state.settings[key], tail: null };
  state.settings[key] = value;
  const save = async () => {
    try {
      const res = await api('save_settings', { [key]: value });
      if (res && res.ok) queue.confirmed = res.settings?.[key] ?? value;
      return res;
    } catch (e) { return { ok: false, error: '保存设置失败，已恢复原值：' + e }; }
  };
  const write = queue.tail ? queue.tail.then(save) : save();
  queue.tail = write;
  pendingSaves.set(key, queue);
  const res = await write;
  const ok = !!(res && res.ok);
  if (queue.tail !== write) return ok;
  pendingSaves.delete(key);
  state.settings[key] = queue.confirmed;
  if (!ok) toast((res && (res.error || res.message)) || '保存设置失败，已恢复原值', 'err');
  if (key === 'theme') applyTheme();
  applySettingsToUI(key, value);
  if (ok && Array.isArray(res.warnings) && res.warnings.length) {
    toast('部分设置已自动规范化：' + res.warnings.join('、'), 'warn');
  }
  if (ok && !opts.silent) toastThrottled('设置已保存', 'ok');
  return ok;
}

function renderEdgeSwitch() {
  const on = state.settings.floating_enabled !== false;
  $('#setFloating').checked = on;
  $('#btnEdge').setAttribute('aria-pressed', String(on));
  $('#btnEdge').title = (on ? '关闭' : '开启') + '单条下载悬浮窗';
}

function applySettingsToUI(changed, submitted) {
  const s = state.settings || {};
  const setVal = (key, id, v) => {
    if (changed && changed !== key) return;
    const el = $(id);
    if (!el) return;
    if (changed && el === document.activeElement && el.matches('input:not([readonly])') &&
        el.value.trim() !== String(submitted).trim()) return;
    el.value = v;
    if (key === 'proxy') el.classList.remove('invalid');
  };
  const setChk = (key, id, v) => {
    if (changed && changed !== key) return;
    const el = $(id); if (el) el.checked = !!v;
  };
  setVal('output_dir', '#setOutputDir', s.output_dir || '');
  setVal('preferred_mode', '#setPreferredMode', s.preferred_mode || 'video');
  setVal('preferred_quality', '#setPreferredQuality', String(s.preferred_quality || 'best'));
  setVal('max_concurrent', '#setMaxConcurrent', String(s.max_concurrent || 2));
  setVal('fragments', '#setFragments', String(s.fragments || 16));
  setVal('download_engine', '#setDownloadEngine', s.download_engine === 'native' ? 'native' : 'auto');
  setVal('audio_format', '#setAudioFormat', s.audio_format || 'mp3');
  setVal('theme', '#setTheme', s.theme === 'dark' ? 'dark' : 'light');
  setVal('proxy', '#setProxy', s.proxy || '');
  setVal('rate_limit', '#setRateLimit', s.rate_limit || '');
  setVal('sub_langs', '#setSubLangs', s.sub_langs || 'zh.*,en.*');
  setVal('filename_template', '#setFilename', s.filename_template || '');
  setChk('subtitles', '#setSubtitles', s.subtitles);
  setChk('embed_subs', '#setEmbedSubs', s.embed_subs);
  if (!changed || changed === 'subtitles') {
    const es = $('#setEmbedSubs'); if (es) es.disabled = !s.subtitles;
  }
  setChk('embed_thumbnail', '#setEmbedThumb', s.embed_thumbnail !== false);
  setChk('auto_retry', '#setAutoRetry', s.auto_retry !== false);
  setChk('autostart', '#setAutostart', !!(state.boot && state.boot.autostart_enabled));
  setChk('auto_check_update', '#setAutoUpdate', s.auto_check_update !== false);
  setChk('clipboard_watch', '#setClipboardWatch', s.clipboard_watch !== false);
  if (!changed || changed === 'floating_enabled') renderEdgeSwitch();
}

function bindSettings() {
  const toggleEdge = async (on) => {
    const saving = setSetting('floating_enabled', on, { silent: true });
    renderEdgeSwitch();
    if (await saving) toast(on ? '已开启悬浮窗，右键可查看更多操作' : '已关闭悬浮窗', 'ok');
  };
  $('#setFloating').onchange = (e) => toggleEdge(e.target.checked);
  $('#btnEdge').onclick = () => toggleEdge(state.settings.floating_enabled === false);
  $('#btnChooseDir').onclick = async () => {
    let dir = '';
    try { dir = await api('choose_folder'); } catch (e) { toast('选择文件夹失败：' + e, 'err'); return; }
    if (dir) {
      const ok = await setSetting('output_dir', dir, { silent: true });
      if (ok) toast('保存位置已更新', 'ok');
    }
  };
  $('#btnOpenDir2').onclick = () => api('open_output_dir');
  $('#btnOpenLogin').onclick = () => openLoginWizard();
  $('#btnLogout').onclick = async () => {
    const ok = await appConfirm({
      title: '清除全部登录数据？',
      message: '将删除本机保存的所有平台登录账号档案与 Cookie（含多账号存档），且不可恢复。之后需要重新登录。',
      okText: '清除全部登录数据', danger: true,
    });
    if (!ok) return;
    try {
      const r = await api('logout');
      if (r && r.ok) {
        state.settings = r.settings;
        await refreshLoginOverview();
        applySettingsToUI();
        toast('已清除登录数据', 'ok');
      } else {
        toast((r && (r.message || r.error)) || '清除登录数据失败', 'err');
      }
    } catch (e) {
      toast('清除登录数据失败：' + e, 'err');
    }
  };
  $('#setMaxConcurrent').onchange = (e) => setSetting('max_concurrent', Number(e.target.value) || 2);
  $('#setFragments').onchange = (e) => setSetting('fragments', Number(e.target.value) || 16);
  const de = $('#setDownloadEngine');
  if (de) de.onchange = (e) => setSetting('download_engine', e.target.value === 'native' ? 'native' : 'auto');
  $('#setAudioFormat').onchange = (e) => setSetting('audio_format', e.target.value);
  $('#setTheme').onchange = (e) => {
    const v = e.target.value === 'dark' ? 'dark' : 'light';
    setSetting('theme', v, { silent: true });
  };
  $('#setSubtitles').onchange = (e) => setSetting('subtitles', e.target.checked);
  $('#setEmbedThumb').onchange = (e) => setSetting('embed_thumbnail', e.target.checked);
  const cw = $('#setClipboardWatch');
  if (cw) cw.onchange = (e) => setSetting('clipboard_watch', e.target.checked);
  $('#setProxy').onchange = (e) => {
    const v = e.target.value.trim();
    if (v && !/^(https?|socks5h?):\/\/[^\s]+$/i.test(v)) {
      e.target.classList.add('invalid');
      toast('代理格式示例：http://127.0.0.1:7890 或 socks5://127.0.0.1:1080', 'warn');
      return;
    }
    e.target.classList.remove('invalid');
    setSetting('proxy', v);
  };
  $('#setAutostart').onchange = async (e) => {
    const want = e.target.checked;
    let r;
    try { r = await api('set_autostart', want); } catch (err) { r = { ok: false, enabled: !want, message: '设置失败：' + err }; }
    if (r && r.settings) state.settings = r.settings;
    state.boot.autostart_enabled = !!(r && r.enabled);
    e.target.checked = state.boot.autostart_enabled;
    toast((r && r.message) || (r && r.ok ? '设置已生效' : '设置开机自启动失败'), r && r.ok ? 'ok' : 'err');
  };

}

/* ============================================================
   login wizard (fool-proof, 3 steps)
   ============================================================ */
const WIZ = {
  open: false, step: 'pick', platform: null, result: null, notice: '', timer: null, busy: false,
  sessionId: 0, flowId: 0, scanSeq: 0, scanSeqs: {}, scanStates: {}, detected: [],
  sysTimer: null, sysInitial: null, sysBusy: false, sysSeq: 0, readSeq: 0, embBusy: false,
};
let embTimer = null;

function loginTargets() {
  return state.boot.platforms.groups.flatMap((g) => g.items).filter((it) => it.login_url);
}

function oauthProneLogin(name) {
  return ['YouTube', 'X（Twitter）', 'Instagram', 'Facebook', 'TikTok'].includes(String(name || ''));
}

function detectedForPlatform(name) {
  return (WIZ.detected || []).filter((d) => d && d.platform === name);
}

function stopEmbeddedPolling() {
  if (embTimer) { clearInterval(embTimer); embTimer = null; }
  WIZ.embBusy = false;
  WIZ.busy = false;
}

function stopSystemPolling() {
  if (WIZ.sysTimer) { clearInterval(WIZ.sysTimer); WIZ.sysTimer = null; }
  if (WIZ.sysInitial) { clearTimeout(WIZ.sysInitial); WIZ.sysInitial = null; }
  WIZ.sysBusy = false;
  WIZ.sysSeq = (WIZ.sysSeq || 0) + 1;
}

function scanStateFor(platform) {
  const key = platform || '__all__';
  const st = WIZ.scanStates && WIZ.scanStates[key];
  if (st) return st;
  if (platform && WIZ.scanStates && WIZ.scanStates.__all__) return WIZ.scanStates.__all__;
  return {
    state: 'scanning',
    message: platform ? `正在检测 ${platform} 的本机浏览器登录态…` : '正在检测本机浏览器已登录账号…',
    browsers: [], detected: [],
  };
}

function openLoginWizard(presetName) {
  stopEmbeddedPolling();
  stopSystemPolling();
  WIZ.sessionId = (WIZ.sessionId || 0) + 1;
  WIZ.flowId = (WIZ.flowId || 0) + 1;
  WIZ.open = true;
  WIZ.step = 'pick';
  WIZ.result = null;
  WIZ.notice = '';
  WIZ.busy = false;
  WIZ.scanSeq = (WIZ.scanSeq || 0) + 1;
  WIZ.scanSeqs = {};
  WIZ.scanStates = {};
  WIZ.detected = [];
  WIZ.sysBusy = false;
  WIZ.embBusy = false;
  if (WIZ.timer) { clearTimeout(WIZ.timer); WIZ.timer = null; }
  const t = presetName ? loginTargets().find((x) => x.name === presetName) : null;
  WIZ.platform = t || null;
  if (t) {
    WIZ.step = 'login_choice';
    WIZ.scanStates[t.name] = { state: 'scanning', message: `正在检测 ${t.name} 的本机浏览器登录态…`, browsers: [], detected: [] };
  } else {
    WIZ.scanStates.__all__ = { state: 'scanning', message: '正在检测本机浏览器已登录账号…', browsers: [], detected: [] };
  }
  const m = $('#loginModal');
  renderWizard();
  pushModal(m);
  try { api('embedded_login_cancel'); } catch (e) { /* invalidate old backend epoch */ }
  startLocalBrowserScan(t ? t.name : '');
}

function closeLoginWizard() {
  if (WIZ.timer) { clearTimeout(WIZ.timer); WIZ.timer = null; }
  stopEmbeddedPolling();
  stopSystemPolling();
  WIZ.sessionId = (WIZ.sessionId || 0) + 1;
  WIZ.flowId = (WIZ.flowId || 0) + 1;
  WIZ.readSeq = (WIZ.readSeq || 0) + 1;
  WIZ.open = false;
  WIZ.step = 'pick';
  WIZ.result = null;
  WIZ.notice = '';
  WIZ.detected = [];
  WIZ.scanStates = {};
  WIZ.scanSeqs = {};
  const m = $('#loginModal');
  try { api('embedded_login_cancel'); } catch (e) { /* ignore */ }
  popModal(m);
}

async function backToPick() {
  stopEmbeddedPolling();
  stopSystemPolling();
  WIZ.flowId = (WIZ.flowId || 0) + 1;
  WIZ.readSeq = (WIZ.readSeq || 0) + 1;
  WIZ.platform = null;
  WIZ.step = 'pick';
  WIZ.notice = '';
  try { await api('embedded_login_cancel'); } catch (e) { /* ignore */ }
  if (!WIZ.open || WIZ.step !== 'pick') return;
  renderWizard();
}

function finishWizardAndRefresh() {
  if (!WIZ.open) return;
  const unverified = !!(WIZ.result && WIZ.result.unverified);
  closeLoginWizard();
  renderLoginStatus();
  applySettingsToUI();
  toast(unverified ? 'cookies.txt 已保存（仅识别格式与平台域，未在线验证）' : '登录态已保存，可以下载更高清了', unverified ? 'warn' : 'ok');
  const url = $('#urlInput').value.trim();
  if (url && !state.parsing) doParse();
}

function afterLoginSuccess(sid, flow) {
  const useSid = sid === undefined ? WIZ.sessionId : sid;
  const useFlow = flow === undefined ? WIZ.flowId : flow;
  if (WIZ.timer) clearTimeout(WIZ.timer);
  refreshLoginOverview();
  WIZ.timer = setTimeout(() => {
    if (WIZ.open && WIZ.sessionId === useSid && WIZ.flowId === useFlow && WIZ.step === 'success') finishWizardAndRefresh();
  }, 3600);
}

function protectedLogin(scan) {
  return !!scan && (scan.code === 'decrypt_failed' || (scan.browsers || []).some((b) => b?.status === 'decrypt_failed'));
}

function showLoginRecovery(platform, result) {
  stopSystemPolling();
  const previous = scanStateFor(platform);
  WIZ.scanSeqs[platform] = ++WIZ.scanSeq;
  WIZ.detected = WIZ.detected.filter((d) => d.platform !== platform);
  WIZ.scanStates[platform] = { ...previous, state: 'done', detected: [], code: result.code, message: result.message || '' };
  WIZ.step = 'login_choice';
  WIZ.notice = '';
  renderWizard();
}

function wizFootDefault() {
  const alternative = WIZ.platform && WIZ.step !== 'login_choice' && !protectedLogin(scanStateFor(WIZ.platform.name));
  return '<span>登录状态仅保存在本机，请勿向他人发送登录文件。</span><span class="grow"></span>' +
    (alternative ? '<button type="button" class="link-btn muted" id="wzBrowserLink">用系统浏览器登录</button>' : '') +
    '<button type="button" class="link-btn muted" id="wzManualLink">已有 cookies.txt？从本机导入</button>';
}

function recoverySteps(scan, platform) {
  const names = [...new Set((scan.browsers || []).filter((b) => b.status === 'decrypt_failed').map((b) => b.name).filter(Boolean))];
  const summary = names.length ? names.join('、') : '浏览器';
  const steps = platform
    ? ['点击下方「应用内登录」，打开 ' + platform + ' 登录页。',
       '在新窗口按平台提示扫码或登录，完成验证后先不要关窗。',
       '回到这里等待「登录成功」。若没有自动完成，点「我已完成登录，立即读取」。']
    : ['在下方选择你要登录的平台。', '点击「应用内登录」，在新窗口扫码或按提示完成登录。'];
  return `<div class="wz-recovery" role="status">
    <b>无法直接使用${esc(summary)}的登录状态</b>
    <p>浏览器保护了登录信息。无需反复关闭浏览器，也不用修改安全设置。</p>
    <ol>${steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ol>
    <details><summary>查看原因</summary>系统加密保护（App-Bound Encryption）限制了从浏览器读取登录信息。应用内登录使用独立窗口。</details>
  </div>`;
}

function renderScanBanner(platform) {
  const scan = scanStateFor(platform);
  const entries = platform ? detectedForPlatform(platform) : (WIZ.detected || []);
  if (scan.state === 'scanning' && !entries.length) {
    return `<div class="wz-scan"><span class="spinner sm"></span><span>${esc(scan.message || '正在检测本机浏览器已登录账号…')}</span></div>`;
  }
  if (entries.length) {
    const seen = new Set();
    const items = entries.filter((e) => {
      const k = `${e.platform}|${e.browser}`;
      if (seen.has(k)) return false;
      seen.add(k); return true;
    });
    if (platform) {
      const btns = items.map((e, i) => `<button type="button" class="btn ${i === 0 ? 'primary' : 'ghost'} sm" data-wz-local="${esc(e.browser)}">使用本机 ${esc(e.browser_name)} 登录态</button>`).join('');
      return `<div class="wz-scan ok"><span class="p-dot p-dot-ok"></span><div class="wz-scan-txt"><b>检测到本机浏览器已登录 ${esc(platform)}</b><span>${items.map((e) => `${esc(e.browser_name)} · ${e.cookies || 0} 条 Cookie`).join(' / ')}</span></div></div><div class="wz-local-list">${btns}</div>`;
    }
    const names = items.slice(0, 6).map((e) => `${esc(e.browser_name)} · ${esc(e.platform)}`).join('、') + (items.length > 6 ? ' 等' : '');
    const single = items.length === 1;
    return `<div class="wz-scan ok"><span class="p-dot p-dot-ok"></span>
      <div class="wz-scan-txt"><b>检测到本机浏览器已登录账号</b><span>${names}</span>
        ${single ? '' : '<span>请在下方选择平台，再选择要使用的浏览器账号。</span>'}
      </div>
      ${single ? '<button type="button" class="btn ghost sm" id="wzUseFirstDetected">一键使用</button>' : ''}
    </div>`;
  }
  if (scan.state === 'scanning') {
    return `<div class="wz-scan"><span class="spinner sm"></span><span>${esc(scan.message || '正在检测本机浏览器已登录账号…')}</span></div>`;
  }
  if (protectedLogin(scan)) return recoverySteps(scan, platform);
  const locked = (scan.browsers || []).filter((b) => b?.status === 'browser_running').map((b) => b.name);
  const help = platform ? '点击「应用内登录」，在弹出的窗口完成验证。' : '请在下方选择平台，再点「应用内登录」。';
  const reason = locked.length ? locked.join('、') + ' 正在使用登录信息。'
    : scan.state === 'error' ? '浏览器检测未完成。' : '没有找到可直接使用的账号。';
  return `<div class="wz-scan" role="status"><span class="p-dot"></span><span>${esc(reason + help)}</span></div>`;
}

function renderWizard() {
  const step = WIZ.step;
  const stepIdx = step === 'pick' ? 1 : (step === 'success' ? 3 : 2);
  $('#wizardSteps').innerHTML = [[1, '选择平台'], [2, '登录并读取'], [3, '完成']].map(([n, label], i) => {
    const idx = i + 1;
    const cls = idx < stepIdx ? 'done' : (idx === stepIdx ? 'active' : '');
    return `${i ? '<span class="w-sep"></span>' : ''}<span class="w-step ${cls}"><span class="n">${idx}</span>${esc(label)}</span>`;
  }).join('');
  const body = $('#wizardBody');
  const foot = $('#wizardFoot');
  foot.innerHTML = '';
  const p = WIZ.platform;

  if (step === 'pick') {
    const ls = loginState();
    const targets = loginTargets();
    body.innerHTML = `
      <div class="wz-title">登录平台账号</div>
      <p class="wz-desc">选择要登录的平台。已有可用账号时，可以直接使用。</p>
      ${ls.active ? `<div class="wz-note info">当前已启用登录态：<b>${esc(ls.title.replace('已登录 · ', ''))}</b>。重新登录一次可以刷新登录状态。</div>` : ''}
      ${renderScanBanner('')}
      <div class="wz-grid">${targets.map((it) => {
        const local = detectedForPlatform(it.name).length > 0;
        return `<button type="button" class="wz-plat ${isLoggedInPlatform(it.name) || local ? 'on' : ''}" data-plat="${esc(it.name)}"><span class="wz-plat-logo">${logoImg(it)}</span><span class="wz-plat-name">${esc(it.name)}</span>${isLoggedInPlatform(it.name) ? '<span class="wz-on" title="已登录"></span>' : (local ? '<span class="wz-local-dot" title="本机浏览器已登录"></span>' : '')}</button>`;
      }).join('')}</div>`;
    applyDynamicStyles(body);
    foot.innerHTML = wizFootDefault();
    $$('#wizardBody .wz-plat').forEach((b) => {
      b.onclick = () => openLoginChoice(b.dataset.plat);
    });
    const useFirst = $('#wzUseFirstDetected');
    if (useFirst) useFirst.onclick = () => {
      const first = (WIZ.detected || [])[0];
      const target = targets.find((item) => item.name === first?.platform);
      if (!target || !first.browser) { toast('请先选择要登录的平台', 'warn'); return; }
      WIZ.platform = target;
      ++WIZ.flowId;
      return wizardReadCookies(first.browser);
    };
    if (WIZ.open && getTopModal() === $('#loginModal') && !$('#loginModal').contains(document.activeElement)) focusFirstInModal($('#loginModal'));
    return;
  }

  if (step === 'login_choice') {
    if (!p) { WIZ.step = 'pick'; renderWizard(); return; }
    const local = detectedForPlatform(p.name);
    const scan = scanStateFor(p.name);
    const oauth = oauthProneLogin(p.name);
    const blocked = !local.length && protectedLogin(scan);
    body.innerHTML = `
      <div class="wz-title">登录 ${esc(p.name)}</div>
      ${renderScanBanner(p.name)}
      ${WIZ.notice && !blocked ? `<div class="wz-note">${esc(WIZ.notice)}</div>` : ''}
      <div class="wz-actions">
        <button type="button" class="btn ${blocked || (!oauth && !local.length) ? 'primary' : 'ghost'}" id="wzEmbedded">${blocked ? '应用内登录' : '应用内登录（独立登录窗口）'}</button>
        ${blocked ? '' : `<button type="button" class="btn ${oauth && !local.length ? 'primary' : 'ghost'}" id="wzSystem">用系统浏览器登录（自动检测）</button>
        <button type="button" class="btn ghost" id="wzReadLocal">读取本机浏览器登录态</button>`}
        <button type="button" class="btn ghost sm" id="wzRescan">重新检测</button>
        <button type="button" class="btn ghost sm" id="wzBack">换一个平台</button>
      </div>
      <div class="wz-hint">${blocked ? '若验证跳转到外部浏览器且未能返回，请在应用内选择平台提供的其他登录方式。' : '使用 Google / Apple 等第三方账号时，可能需要在系统浏览器中完成验证。'}</div>`;
    applyDynamicStyles(body);
    foot.innerHTML = wizFootDefault();
    $$('#wizardBody [data-wz-local]').forEach((b) => {
      b.onclick = () => wizardReadCookies(b.dataset.wzLocal);
    });
    if ($('#wzSystem')) $('#wzSystem').onclick = () => startSystemBrowserLogin(p.name);
    $('#wzEmbedded').onclick = () => startEmbeddedLogin(p.name);
    if ($('#wzReadLocal')) $('#wzReadLocal').onclick = () => wizardReadCookies(null);
    $('#wzRescan').onclick = () => {
      WIZ.notice = '';
      WIZ.detected = (WIZ.detected || []).filter((d) => d && d.platform !== p.name);
      startLocalBrowserScan(p.name);
    };
    $('#wzBack').onclick = () => backToPick();
    return;
  }

  if (step === 'embedded') {
    const name = p ? p.name : '平台';
    body.innerHTML = `
      <div class="wz-title">在登录窗口中登录 ${esc(name)}</div>
      <p class="wz-desc">请在新窗口完成验证，看到账号头像或个人主页后回到这里。</p>
      <div class="wz-wait">
        <span class="spinner"></span>
        <div class="wz-wait-txt">
          <div class="wz-wait-ttl" id="wzWaitTitle">等待你在登录窗口中完成登录…</div>
          <div class="wz-wait-sub" id="wzWaitSub">扫码后等待页面跳转即可，通常几秒钟自动完成</div>
        </div>
      </div>
      <div class="wz-note info" id="wzLocalHint">${protectedLogin(scanStateFor(name)) ? '本机浏览器受保护，请尽量在独立窗口内完成登录，不用反复关闭浏览器。' : '如果跳转到系统浏览器，请完成验证后回到本窗口。'}</div>
      <div class="wz-steps">
        <div class="wz-step-item"><span class="n">1</span><div><div class="t">在弹出的登录窗口里扫码或输入账号</div><div class="d">使用 Google / Apple 登录时若跳转到系统浏览器，请在那里完成验证</div></div></div>
        <div class="wz-step-item"><span class="n">2</span><div><div class="t">等待这里显示「登录成功」</div><div class="d">若页面已登录但仍在等待，点击下方「我已完成登录，立即读取」。</div></div></div>
      </div>
      ${WIZ.notice ? `<div class="wz-note">${esc(WIZ.notice)}</div>` : ''}
      <div class="wz-actions">
        <button type="button" class="btn primary" id="wzRead">我已完成登录，立即读取</button>
        <button type="button" class="btn ghost" id="wzReopen">重新打开登录窗口</button>
        <button type="button" class="btn ghost" id="wzBack">换一个平台</button>
      </div>`;
    foot.innerHTML = wizFootDefault();
    $('#wzRead').onclick = () => embeddedManualFinish();
    $('#wzReopen').onclick = () => { if (p) startEmbeddedLogin(p.name); };
    $('#wzBack').onclick = () => backToPick();
    return;
  }

  if (step === 'embedded_closed') {
    body.innerHTML = `
      <div class="wz-title">还没有检测到登录</div>
      <p class="wz-desc">点击「重新打开登录窗口」，完成验证后先不要关闭弹窗。回到这里，点击「我已完成登录，立即读取」。</p>
      ${WIZ.notice ? `<details class="wz-hint"><summary>查看原因</summary>${esc(WIZ.notice)}</details>` : ''}
      <div class="wz-actions">
        <button type="button" class="btn primary big" id="wzReopen">重新打开登录窗口</button>
        ${protectedLogin(scanStateFor(p?.name)) ? '' : '<button type="button" class="btn ghost" id="wzSystem">用系统浏览器登录（自动检测）</button>'}
        <button type="button" class="btn ghost" id="wzBack">换一个平台</button>
      </div>`;
    foot.innerHTML = wizFootDefault();
    $('#wzReopen').onclick = () => { if (p) startEmbeddedLogin(p.name); else { WIZ.step = 'pick'; renderWizard(); } };
    const sb = $('#wzSystem');
    if (sb) sb.onclick = () => { if (p) startSystemBrowserLogin(p.name); };
    $('#wzBack').onclick = () => backToPick();
    return;
  }

  if (step === 'guide') {
    const name = p ? p.name : '平台';
    body.innerHTML = `
      <div class="wz-title">在系统浏览器中登录 ${esc(name)}</div>
      <p class="wz-desc">在弹出的浏览器页面完成登录，软件会在后台自动识别本次新登录并保存。</p>
      <div class="wz-wait">
        <span class="spinner"></span>
        <div class="wz-wait-txt">
          <div class="wz-wait-ttl">等待你在系统浏览器完成登录…</div>
          <div class="wz-wait-sub">使用 Google / Apple 等第三方账号登录也可以；验证完成后若浏览器仍开着，关闭浏览器窗口即可自动读取</div>
        </div>
      </div>
      <div class="wz-steps">
        <div class="wz-step-item"><span class="n">1</span><div><div class="t">在弹出的系统浏览器页面完成登录</div><div class="d">支持账号密码、扫码、Google / Apple 等第三方登录</div></div></div>
        <div class="wz-step-item"><span class="n">2</span><div><div class="t">回到本窗口等待自动识别</div><div class="d">仅在本次登录产生新的 Cookie 后自动完成；若检测到旧账号不会自动覆盖，可点下方手动读取确认</div></div></div>
      </div>
      ${WIZ.notice ? `<div class="wz-note">${esc(WIZ.notice)}</div>` : ''}
      <div class="wz-actions">
        <button type="button" class="btn primary big" id="wzRead">我已登录，立即读取登录态</button>
        <button type="button" class="btn ghost" id="wzReopen">重新打开登录页</button>
        <button type="button" class="btn ghost" id="wzBack">换一个平台</button>
      </div>`;
    foot.innerHTML = wizFootDefault();
    $('#wzRead').onclick = () => wizardReadCookies(null);
    $('#wzReopen').onclick = async () => { if (p && p.login_url) { await api('open_url', p.login_url); toast('已重新打开登录页', 'ok'); } };
    $('#wzBack').onclick = () => backToPick();
    return;
  }

  if (step === 'reading') {
    body.innerHTML = `
      <div class="wz-reading">
        <span class="spinner lg"></span>
        <div class="wz-title">正在读取登录态…</div>
        <p class="wz-desc">正在读取本机浏览器与登录窗口中的登录态…</p>
      </div>`;
    return;
  }

  if (step === 'close_browser') {
    const names = ((WIZ.result && WIZ.result.running) || []).map((b) => b.name).join('、') || '浏览器';
    body.innerHTML = `
      <div class="wz-title">还差一步：先关闭 ${esc(names)}</div>
      <p class="wz-desc">${esc(names)} 正在运行，浏览器会锁住 Cookie 文件，所以暂时读不到。关掉它再点一次就好。</p>
      <div class="wz-steps">
        <div class="wz-step-item"><span class="n">1</span><div><div class="t">关闭 ${esc(names)} 的所有窗口</div></div></div>
        <div class="wz-step-item"><span class="n">2</span><div><div class="t">回到这里点「我已关闭，重新检测」</div></div></div>
      </div>
      <div class="wz-actions">
        <button type="button" class="btn primary big" id="wzRead">我已关闭，重新检测</button>
        <button type="button" class="btn ghost" id="wzReopen">重新打开登录页</button>
        <button type="button" class="btn ghost" id="wzBack">换一个平台</button>
      </div>`;
    foot.innerHTML = wizFootDefault();
    $('#wzRead').onclick = () => wizardReadCookies(null);
    $('#wzReopen').onclick = async () => { if (p && p.login_url) { await api('open_url', p.login_url); toast('已重新打开登录页', 'ok'); } };
    $('#wzBack').onclick = () => backToPick();
    return;
  }

  if (step === 'manual') {
    body.innerHTML = `
      <div class="wz-title">用 cookies.txt 文件登录</div>
      <p class="wz-desc">使用 cookies.txt 文件登录</p>
      <div class="wz-steps">
        <div class="wz-step-item"><span class="n">1</span><div><div class="t">安装「Get cookies.txt LOCALLY」扩展</div><div class="d"><button type="button" class="link-btn" id="wzExtStore">打开扩展商店</button></div></div></div>
        <div class="wz-step-item"><span class="n">2</span><div><div class="t">登录后点扩展的 Export 导出 cookies.txt</div></div></div>
        <div class="wz-step-item"><span class="n">3</span><div><div class="t">选择刚导出的 cookies.txt</div></div></div>
      </div>
      ${WIZ.notice ? `<div class="wz-note">${esc(WIZ.notice)}</div>` : ''}
      <div class="wz-actions">
        <button type="button" class="btn primary big" id="wzChooseFile">选择 cookies.txt 文件</button>
        <button type="button" class="btn ghost" id="wzBack">返回一键登录</button>
      </div>`;
    $('#wzExtStore').onclick = () => api('open_url', 'https://chromewebstore.google.com/search/get%20cookies.txt');
    $('#wzBack').onclick = () => backToPick();
    $('#wzChooseFile').onclick = () => wizardChooseFile();
    return;
  }

  if (step === 'success') {
    const r = WIZ.result || {};
    const src = r.browser_name || (p ? p.name : '') || '';
    const cookieTxt = r.cookies ? ` · ${r.cookies} 条 Cookie` : '';
    body.innerHTML = `
      <div class="wz-success">
        <div class="ok-badge">${ICON.check}</div>
        <div class="wz-title">${r.unverified ? 'cookies.txt 已读取（未在线验证）' : '登录成功'}</div>
        <p class="wz-desc">${esc(r.message || '登录成功')}</p>
        ${src ? `<div class="wz-src"><span class="p-dot p-dot-ok"></span>${esc(src)}${esc(cookieTxt)}</div>` : ''}
        <div class="wz-hint">登录态只保存在本机；退出浏览器或重启软件后依然有效，随时可以在「设置」里退出登录。</div>
        <div class="wz-actions wz-actions-center"><button type="button" class="btn primary" id="wzDone">完成</button></div>
      </div>`;
    $('#wzDone').onclick = () => finishWizardAndRefresh();
    return;
  }
}

function startLocalBrowserScan(forPlatform) {
  if (!WIZ.open) return;
  const key = forPlatform || '__all__';
  const sid = WIZ.sessionId;
  const seq = ++WIZ.scanSeq;
  WIZ.scanSeqs[key] = seq;
  WIZ.scanStates[key] = {
    state: 'scanning',
    message: forPlatform ? `正在检测 ${forPlatform} 的本机浏览器登录态…` : '正在检测本机浏览器已登录账号…',
    browsers: [], detected: [],
  };
  if ((WIZ.step === 'pick' && !forPlatform) || (WIZ.step === 'login_choice' && WIZ.platform && WIZ.platform.name === forPlatform)) renderWizard();
  (async () => {
    let r = null;
    try { r = await api('browser_login_scan', forPlatform || null); } catch (e) { r = null; }
    if (!WIZ.open || WIZ.sessionId !== sid || WIZ.scanSeqs[key] !== seq) return;
    if (r && r.ok) {
      const det = (r.detected || []).filter((d) => d?.platform && d.browser && (!forPlatform || d.platform === forPlatform));
      if (!forPlatform) {
        // A platform-specific check started after the all-browser scan owns that platform.
        const newer = (d) => (WIZ.scanSeqs[d.platform] || 0) > seq;
        WIZ.detected = det.filter((d) => !newer(d)).concat(WIZ.detected.filter(newer));
      } else {
        const others = (WIZ.detected || []).filter((d) => d && d.platform !== forPlatform);
        WIZ.detected = others.concat(det);
      }
      WIZ.scanStates[key] = { state: 'done', code: r.code, message: r.message || '', browsers: r.browsers || [], detected: det };
    } else {
      WIZ.scanStates[key] = { state: 'error', code: r?.code, message: r?.message || '检测本机浏览器登录态失败', browsers: r?.browsers || [], detected: [] };
    }
    if ((WIZ.step === 'pick' && !forPlatform) || (WIZ.step === 'login_choice' && WIZ.platform && WIZ.platform.name === forPlatform)) renderWizard();
  })();
}

function openLoginChoice(platformName) {
  const t = loginTargets().find((x) => x.name === platformName);
  if (!t) return;
  WIZ.flowId = (WIZ.flowId || 0) + 1;
  WIZ.readSeq = (WIZ.readSeq || 0) + 1;
  stopSystemPolling();
  stopEmbeddedPolling();
  try { api('embedded_login_cancel'); } catch (e) { /* invalidate old epoch */ }
  WIZ.platform = t;
  WIZ.step = 'login_choice';
  WIZ.notice = '';
  const all = WIZ.scanStates.__all__;
  if (!WIZ.scanStates[t.name] && protectedLogin(all) && !all.browsers.some((b) => b.status === 'ok')) {
    WIZ.scanStates[t.name] = { ...all, state: 'done' };
  }
  if (!WIZ.scanStates[t.name]) {
    WIZ.scanStates[t.name] = { state: 'scanning', message: `正在检测 ${t.name} 的本机浏览器登录态…`, browsers: [], detected: [] };
  }
  renderWizard();
  if (!detectedForPlatform(t.name).length && WIZ.scanStates[t.name].state !== 'done') {
    startLocalBrowserScan(t.name);
  }
}

async function startSystemBrowserLogin(platformName) {
  const t = loginTargets().find((x) => x.name === platformName);
  if (!t) return;
  stopEmbeddedPolling();
  stopSystemPolling();
  WIZ.readSeq = (WIZ.readSeq || 0) + 1;
  const sid = WIZ.sessionId;
  const flow = ++WIZ.flowId;
  WIZ.platform = t;
  WIZ.result = null;
  WIZ.notice = '正在准备检测本次登录变化…';
  WIZ.step = 'guide';
  renderWizard();
  try { await api('embedded_login_cancel'); } catch (e) { /* bump epoch to cancel stale reads */ }
  const valid = () => WIZ.open && WIZ.sessionId === sid && WIZ.flowId === flow && WIZ.step === 'guide' && WIZ.platform && WIZ.platform.name === platformName;
  if (!valid()) return;
  try { await api('browser_login_baseline', platformName); } catch (e) { /* best effort */ }
  if (!valid()) return;
  WIZ.notice = '正在等待你在浏览器中完成登录，完成后会自动识别本次新登录…';
  renderWizard();
  if (t.login_url) {
    try { api('open_url', t.login_url); } catch (e) { /* ignore */ }
  }
  if (WIZ.sysTimer) clearInterval(WIZ.sysTimer);
  WIZ.sysTimer = setInterval(systemBrowserPoll, 4000);
  WIZ.sysInitial = setTimeout(() => { if (valid()) systemBrowserPoll(); }, 1800);
}

async function systemBrowserPoll() {
  if (!WIZ.open || WIZ.step !== 'guide' || WIZ.sysBusy) return;
  const platformName = WIZ.platform ? WIZ.platform.name : '';
  if (!platformName) return;
  const sid = WIZ.sessionId;
  const flow = WIZ.flowId;
  const seq = ++WIZ.sysSeq;
  WIZ.sysBusy = true;
  let res = null;
  try { res = await api('auto_login', platformName, null, true); } catch (e) { res = null; }
  if (!WIZ.open || WIZ.sessionId !== sid || WIZ.flowId !== flow || WIZ.step !== 'guide'
      || !WIZ.platform || WIZ.platform.name !== platformName || seq !== WIZ.sysSeq) return;
  WIZ.sysBusy = false;
  if (res && res.settings && res.ok) state.settings = res.settings;
  if (res && res.ok) {
    stopSystemPolling();
    WIZ.result = res;
    WIZ.notice = '';
    WIZ.step = 'success';
    renderWizard();
    afterLoginSuccess(sid, flow);
    return;
  }
  if (res?.code === 'decrypt_failed' || res?.code === 'no_browser') {
    showLoginRecovery(platformName, res);
    return;
  }
  if (res && (res.code === 'baseline_missing' || res.code === 'login_unchanged')) {
    stopSystemPolling();
    WIZ.notice = (res.message || '未检测到新的登录状态。') + ' 如已完成本次登录，可点下方「我已登录，立即读取登录态」手动确认使用。';
  } else if (res && res.code === 'browser_running') {
    const names = ((res.running || []).map((b) => b.name).join('、')) || '浏览器';
    WIZ.notice = `检测到 ${names} 正在运行：完成登录后请关闭 ${names} 的所有窗口，软件会自动读取本次新登录。`;
  } else if (res && res.code === 'platform_not_found') {
    WIZ.notice = `等待在系统浏览器完成 ${platformName} 登录，完成后会自动识别本次新登录…`;
  } else {
    WIZ.notice = `等待在系统浏览器完成 ${platformName} 登录，完成后会自动识别本次新登录…`;
  }
  renderWizard();
}

async function wizardReadCookies(browserId) {
  const platformName = WIZ.platform ? WIZ.platform.name : '';
  if (!platformName) return;
  stopSystemPolling();
  const sid = WIZ.sessionId;
  const flow = WIZ.flowId;
  const req = ++WIZ.readSeq;
  const valid = () => WIZ.open && WIZ.sessionId === sid && WIZ.flowId === flow && WIZ.readSeq === req && WIZ.platform && WIZ.platform.name === platformName;
  WIZ.step = 'reading';
  renderWizard();
  let res;
  try {
    res = await api('auto_login', platformName, browserId || null);
  } catch (e) {
    res = { ok: false, code: 'exception', message: '读取登录态出错：' + e };
  }
  if (!valid()) return;
  if (res && res.settings) state.settings = res.settings;
  WIZ.result = res;
  if (res && res.ok) {
    WIZ.step = 'success';
    WIZ.notice = '';
    renderWizard();
    afterLoginSuccess(sid, flow);
    return;
  }
  if (res && res.code === 'browser_running') {
    WIZ.step = 'close_browser';
    renderWizard();
    return;
  }
  if (res?.code === 'decrypt_failed') {
    showLoginRecovery(platformName, res);
    return;
  }
  WIZ.notice = (res && res.message) || '读取失败，请重试。';
  if (res && (res.code === 'platform_not_found' || res.code === 'no_cookies' || res.code === 'no_browser'
      || res.code === 'baseline_missing' || res.code === 'login_unchanged')) {
    WIZ.step = 'login_choice';
    if (res.code === 'platform_not_found' || res.code === 'no_cookies') {
      WIZ.detected = (WIZ.detected || []).filter((d) => d && d.platform !== platformName);
    }
  } else {
    WIZ.step = 'guide';
  }
  renderWizard();
}

/* ---------- embedded (in-app) login flow ---------- */
async function startEmbeddedLogin(platformName) {
  const t = loginTargets().find((x) => x.name === platformName);
  if (!t) return;
  stopEmbeddedPolling();
  stopSystemPolling();
  const sid = WIZ.sessionId;
  const flow = ++WIZ.flowId;
  WIZ.readSeq = (WIZ.readSeq || 0) + 1;
  WIZ.platform = t;
  WIZ.result = null;
  WIZ.notice = '';
  WIZ.step = 'embedded';
  renderWizard();
  const readButton = $('#wzRead');
  readButton.disabled = true;
  $('#wzWaitTitle').textContent = '正在打开登录窗口…';
  $('#wzWaitSub').textContent = '请在新窗口完成验证后再读取。';
  const valid = () => WIZ.open && WIZ.sessionId === sid && WIZ.flowId === flow && WIZ.step === 'embedded' && WIZ.platform && WIZ.platform.name === platformName;
  let r;
  try { r = await api('embedded_login_start', t.name); } catch (e) { r = { ok: false, message: '打开登录窗口失败：' + e }; }
  // Navigation already canceled the old request. A late reply cannot cancel a newer login.
  if (!valid()) return;
  if (!r || !r.ok) {
    WIZ.notice = (r && r.message) || '无法打开登录窗口，请重试或改用备选方式。';
    WIZ.step = 'embedded_closed';
    renderWizard();
    return;
  }
  readButton.disabled = false;
  $('#wzWaitTitle').textContent = '等待你在登录窗口中完成登录…';
  startEmbeddedPolling();
}

function startEmbeddedPolling() {
  stopEmbeddedPolling();
  embTimer = setInterval(pollEmbedded, 900);
  pollEmbedded();
}

async function pollEmbedded() {
  if (!WIZ.open || WIZ.step !== 'embedded') { stopEmbeddedPolling(); return; }
  if (WIZ.embBusy) return;
  const sid = WIZ.sessionId;
  const flow = WIZ.flowId;
  const platformName = WIZ.platform ? WIZ.platform.name : '';
  WIZ.embBusy = true;
  let st = null;
  try { st = await api('embedded_login_poll'); } catch (e) { st = null; }
  if (!WIZ.open || WIZ.sessionId !== sid || WIZ.flowId !== flow || WIZ.step !== 'embedded'
      || !WIZ.platform || WIZ.platform.name !== platformName) return;
  WIZ.embBusy = false;
  const res = st && st.result;
  if (res && res.ok) {
    stopEmbeddedPolling();
    if (res.settings) state.settings = res.settings;
    WIZ.result = res;
    WIZ.notice = '';
    WIZ.step = 'success';
    renderWizard();
    afterLoginSuccess(sid, flow);
    return;
  }
  if ((res && !res.ok) || (st?.open === false && st.waiting === false)) {
    stopEmbeddedPolling();
    if (res?.settings && res.code !== 'canceled') state.settings = res.settings;
    WIZ.notice = res?.message || '本次登录窗口已关闭，请重新打开。';
    WIZ.step = 'embedded_closed';
    renderWizard();
    return;
  }
  updateEmbeddedStatus(st);
}

function updateEmbeddedStatus(st) {
  const t = $('#wzWaitTitle');
  const sub = $('#wzWaitSub');
  const hint = $('#wzLocalHint');
  const protectedBrowser = protectedLogin(scanStateFor(WIZ.platform?.name)) || /App-Bound|系统加密/i.test(st?.local_hint || '');
  if (hint && protectedBrowser) hint.textContent = '请在弹出的独立窗口内完成登录。若第三方验证无法返回，请改用平台提供的其他登录方式。';
  else if (hint && st && st.local_hint) hint.textContent = st.local_hint;
  if (!t || !sub) return;
  const p = WIZ.platform;
  const name = p ? p.name : '';
  const n = (st && st.domain_cookies) || 0;
  if (protectedBrowser && st?.open) {
    t.textContent = `等待你在独立窗口登录 ${name}…`;
    sub.textContent = '验证后回到这里。如仍未显示成功，点击「我已完成登录，立即读取」。';
    return;
  }
  if (n > 0) {
    t.textContent = `已检测到 ${name} 的 ${n} 条站点 Cookie，等待账号登录完成…`;
    sub.textContent = '如果已通过系统浏览器完成验证，请回到窗口；仅在检测到本次新登录变化后自动完成';
  } else if (st && !st.open && !st.result) {
    t.textContent = '登录窗口已关闭，正在确认登录状态…';
  } else {
    t.textContent = '等待你在登录窗口中完成登录…';
    sub.textContent = '扫码后等待页面跳转即可；使用 Google / Apple 登录跳转系统浏览器时，完成验证后关闭浏览器即可自动识别本次登录';
  }
}

async function embeddedManualFinish() {
  if (WIZ.busy) return;
  if (!WIZ.platform) return;
  const sid = WIZ.sessionId;
  const flow = WIZ.flowId;
  const platformName = WIZ.platform.name;
  WIZ.busy = true;
  let r;
  try { r = await api('embedded_login_finish'); } catch (e) { r = { ok: false, message: '读取登录态出错：' + e }; }
  if (!WIZ.open || WIZ.sessionId !== sid || WIZ.flowId !== flow || WIZ.step !== 'embedded'
      || !WIZ.platform || WIZ.platform.name !== platformName) return;
  WIZ.busy = false;
  if (r && r.ok) {
    stopEmbeddedPolling();
    if (r.settings) state.settings = r.settings;
    WIZ.result = r;
    WIZ.notice = '';
    WIZ.step = 'success';
    renderWizard();
    afterLoginSuccess(sid, flow);
    return;
  }
  const code = (r && r.code) || '';
  if (code === 'not_open' || code === 'canceled') {
    stopEmbeddedPolling();
    WIZ.notice = (r && r.message) || '登录窗口已经关闭，请重新打开。';
    WIZ.step = 'embedded_closed';
    renderWizard();
    return;
  }
  WIZ.notice = (r && r.message) || '还没有检测到登录，请完成登录后再试一次。';
  if (WIZ.step === 'embedded') renderWizard();
}

async function wizardChooseFile() {
  if (!WIZ.open || WIZ.step !== 'manual') return;
  const sid = WIZ.sessionId, flow = WIZ.flowId, req = ++WIZ.readSeq;
  const current = () => WIZ.open && WIZ.sessionId === sid && WIZ.flowId === flow && WIZ.readSeq === req;
  let f;
  try {
    f = await api('choose_cookies_file');
  } catch (e) {
    f = null;
  }
  if (!current() || WIZ.step !== 'manual' || !f) return;
  let check = null;
  try { check = await api('validate_cookies_file', f); } catch (e) { check = null; }
  if (!current() || WIZ.step !== 'manual') return;
  if (!check || !check.ok) {
    WIZ.notice = (check && check.message) || '没有解析到有效的 cookies.txt，请检查文件内容或格式。';
    WIZ.step = 'manual';
    renderWizard();
    return;
  }
  WIZ.step = 'reading';
  renderWizard();
  try {
    const saved = await api('save_settings', { cookie_mode: 'file', cookies_file: f, login_origin: 'file' });
    if (!current() || WIZ.step !== 'reading') return;
    if (saved && saved.ok) {
      state.settings = saved.settings;
      invalidateLoginHealth();
      WIZ.result = {
        ok: true, unverified: true, browser_name: 'cookies.txt', cookies: check.count,
        message: (check.message || '已读取 cookies.txt') + '。仅表示文件格式与平台域可识别，是否有效请在设置中检查登录态。',
      };
      WIZ.step = 'success';
      WIZ.notice = '';
      renderWizard();
      afterLoginSuccess();
      return;
    }
  } catch (e) { /* fallthrough */ }
  if (!current() || WIZ.step !== 'reading') return;
  WIZ.notice = '保存 cookies.txt 失败，请重新选择文件。';
  WIZ.step = 'manual';
  renderWizard();
}

function bindWizard() {
  $('#btnWizardClose').onclick = () => { if (WIZ.step !== 'reading') closeLoginWizard(); };
  $('#loginModal').addEventListener('click', async (e) => {
    const ml = e.target.closest('#wzManualLink');
    if (ml) {
      stopEmbeddedPolling();
      stopSystemPolling();
      const sid = WIZ.sessionId, flow = ++WIZ.flowId;
      try { await api('embedded_login_cancel'); } catch (err) { /* ignore */ }
      if (!WIZ.open || WIZ.sessionId !== sid || WIZ.flowId !== flow) return;
      WIZ.notice = '';
      WIZ.step = 'manual';
      renderWizard();
      return;
    }
    const bl = e.target.closest('#wzBrowserLink');
    if (bl) {
      if (!WIZ.platform) { toast('请先选择要登录的平台', 'warn'); return; }
      startSystemBrowserLogin(WIZ.platform.name);
    }
  });
}
function anyModalOpen() {
  syncModalStackZ();
  const cm = $('#closeModal');
  return !!(modalStack.length > 0 || WIZ.open || welcomeOpen || clipPromptOpen || state.updModalOpen || confirmOpen || closeModalOpen || (cm && !cm.classList.contains('hidden')) || $$('.modal').some(isModalVisible));
}
function closeTopModalByEsc() {
  const top = getTopModal();
  if (!top) return false;
  switch (top.id) {
    case 'confirmModal':
      resolveConfirm(false);
      return true;
    case 'closeModal':
      closeCloseModal();
      return true;
    case 'welcomeModal':
      closeWelcome(true);
      return true;
    case 'updateModal':
      closeUpdateModal(false);
      return true;
    case 'clipModal':
      closeClipPrompt('session');
      return true;
    case 'loginModal':
      if (WIZ.step !== 'reading') closeLoginWizard();
      return true;
    default:
      popModal(top);
      return true;
  }
}
async function handleGlobalPaste() {
  let r = null;
  try { r = await api('clipboard_read', true); } catch (_) { r = null; }
  const txt = String((r && r.text) || '').trim();
  if (!txt) { toast('剪贴板是空的', 'warn'); return; }
  let ext = null;
  try { ext = await api('extract_batch_links', txt); } catch (_) { ext = null; }
  const urls = (ext && ext.ok && Array.isArray(ext.urls)) ? ext.urls.filter(Boolean) : [];
  if (!urls.length) {
    toast('剪贴板中未识别到支持的视频链接', 'info');
    return;
  }
  switchPage('download');
  if (urls.length > 1) {
    setUrlMode('batch');
    const ta = $('#urlBatch'); if (ta) ta.value = txt;
    runBatchFromText(txt);
  } else {
    setUrlMode('single');
    const inp = $('#urlInput'); if (inp) inp.value = urls[0];
    doParse();
  }
}
function bindKeys() {
  document.addEventListener('keydown', (e) => {
    const tag = ((document.activeElement && document.activeElement.tagName) || '').toLowerCase();
    const typing = tag === 'input' || tag === 'textarea' || tag === 'select';
    const anyModal = anyModalOpen();
    if (e.key === 'Tab') {
      const top = getTopModal();
      if (top) {
        const focusables = getModalFocusables(top);
        if (focusables.length) {
          const first = focusables[0];
          const last = focusables[focusables.length - 1];
          if (!top.contains(document.activeElement)) { e.preventDefault(); first.focus(); return; }
          if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); return; }
          if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); return; }
        } else {
          e.preventDefault();
          const panel = getModalPanel(top);
          if (panel) {
            if (!panel.hasAttribute('tabindex')) panel.setAttribute('tabindex', '-1');
            try { panel.focus(); } catch (_) { /* ignore */ }
          }
        }
        return;
      }
    }
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'o') {
      if (anyModal || typing) return;
      e.preventDefault(); api('open_output_dir'); return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && !typing && !anyModal) {
      const k = e.key.toLowerCase();
      if (k === '1') { e.preventDefault(); switchPage('download'); return; }
      if (k === '2') { e.preventDefault(); switchPage('platforms'); return; }
      if (k === '3') { e.preventDefault(); switchPage('settings'); return; }
      if (k === 'q') { e.preventDefault(); openCloseModal(); return; }
      if (k === 'b') {
        e.preventDefault();
        const next = state.urlMode === 'batch' ? 'single' : 'batch';
        switchPage('download');
        setUrlMode(next);
        if (next === 'batch') toast('已切换到批量模式', 'ok');
        return;
      }
      if (k === 'v') {
        e.preventDefault();
        handleGlobalPaste();
        return;
      }
    }
    if (e.key === '?' && !typing && !anyModal) { e.preventDefault(); openWelcome(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      if (anyModal || typing) return;
      e.preventDefault();
      if (state.activePage !== 'platforms') switchPage('platforms');
      const s = $('#platSearch');
      if (s) { s.focus(); s.select(); }
      return;
    }
    if (e.key === 'Escape') {
      if (closeTopModalByEsc()) return;
      const ae = document.activeElement;
      if (ae && ae.id === 'platSearch') {
        if (ae.value) { ae.value = ''; setFilter('', 'plat'); }
        ae.blur();
      }
    }
  });
}

/* ============================================================
   platforms
   ============================================================ */
function setFilter(q, source) {
  state.platformFilter = q;
  const ps = $('#platSearch');
  if (ps && source !== 'plat') ps.value = q;
  renderPlatforms();
}

function platCardHtml(it) {
  const logged = isLoggedInPlatform(it.name);
  const verified = isVerifiedPlatform(it.name);
  const expired = isExpiredPlatform(it.name);
  const actions = [];
  if (it.login_url) actions.push(`<button type="button" class="link-btn muted" data-login-plat="${esc(it.name)}" title="${logged ? '重新登录 / 切换账号' : '一键登录，解锁最高清画质'}">${logged ? '切换' : '登录'}</button>`);
  if (it.url) actions.push(`<button type="button" class="link-btn muted" data-open-url="${esc(it.url)}" title="打开网站">官网</button>`);
  let tag = '';
  if (logged) {
    if (verified) tag = '<span class="mini-tag ok">已验证</span>';
    else if (expired) tag = '<span class="mini-tag warn">已失效/过期</span>';
    else tag = '<span class="mini-tag warn" title="仅检测到 Cookie，尚未在线验证">已保存（未验证）</span>';
  } else if (it.login) tag = '<span class="mini-tag" title="需要登录才能解锁最高清画质">登录解锁最高清</span>';
  return `<div class="plat-card ${logged ? 'logged' : ''}">
    <div class="plat-logo">${logoImg(it)}</div>
    <div class="plat-body">
      <div class="plat-top"><span class="plat-name">${esc(it.name)}</span>${tag}</div>
      <div class="plat-domain" title="${esc(it.domain)}">${esc(it.domain)}</div>
      <div class="plat-note" title="${esc(it.note || '公开内容可直接解析下载')}">${esc(it.note || '公开内容可直接解析下载')}</div>
      <div class="plat-foot"><span class="plat-links">${actions.join('')}</span></div>
    </div>
  </div>`;
}

function renderPlatforms() {
  const groups = state.boot.platforms.groups;
  const ex = state.boot.extractors;
  const all = groups.flatMap((g) => g.items);
  $('#platStats').innerHTML = `
    <div class="stat"><div class="num">${all.length}</div><div class="lbl">精选平台</div></div>
    <div class="stat"><div class="num">${Number(ex.working).toLocaleString()}</div><div class="lbl">支持站点</div></div>`;
  const q = state.platformFilter.trim().toLowerCase();
  const match = (it) => !q || [it.name, it.domain, it.note, it.short, ...(it.match || [])].join(' ').toLowerCase().includes(q);
  const html = [];
  groups.forEach((g) => {
    const items = g.items.filter(match);
    if (!items.length) return;
    html.push(`<div class="group-title">${esc(g.name)}<span class="group-count">${items.length} 个${q ? '匹配' : ''}</span></div>`);
    html.push(`<div class="plat-grid">${items.map(platCardHtml).join('')}</div>`);
  });
  const pg = $('#platformGroups');
  pg.innerHTML = html.join('') || `<div class="card"><div class="empty-state">没有找到匹配「${esc(state.platformFilter)}」的平台</div></div>`;
  applyDynamicStyles(pg);
  $$('#platformGroups [data-open-url]').forEach((b) => {
    b.onclick = () => { if (b.dataset.openUrl) api('open_url', b.dataset.openUrl); };
  });
  $$('#platformGroups [data-login-plat]').forEach((b) => {
    b.onclick = () => openLoginWizard(b.dataset.loginPlat);
  });
}

function bindPlatforms() {
  let pTimer = null;
  const ps = $('#platSearch');
  if (ps) ps.addEventListener('input', (e) => {
    const q = e.target.value;
    clearTimeout(pTimer);
    pTimer = setTimeout(() => setFilter(q, 'plat'), 90);
  });
}

/* ============================================================
   URL modes: single link / batch paste
   ============================================================ */
function setUrlMode(mode) {
  const previous = state.urlMode;
  const overview = $('.download-overview');
  const oldHeight = previous !== mode && overview?.offsetHeight;
  state.urlMode = mode === 'batch' ? 'batch' : 'single';
  syncUrlField();
  const single = state.urlMode === 'single';
  const sr = $('#singleRow'); if (sr) sr.classList.toggle('hidden', !single);
  const br = $('#batchRow'); if (br) br.classList.toggle('hidden', single);
  const tip = $('#urlTip'); if (tip) tip.classList.toggle('hidden', !single);
  $('.url-card').classList.toggle('batch-mode', !single);
  $$('#urlModeSeg button').forEach((b) => b.classList.toggle('active', b.dataset.umode === state.urlMode));
  if (oldHeight && overview.animate && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    overview.getAnimations().filter(a => a.id === 'link-height').forEach(a => a.cancel());
    const height = overview.offsetHeight;
    if (height !== oldHeight) {
      overview.animate([{ height: oldHeight + 'px', overflow: 'clip' }, { height: height + 'px', overflow: 'clip' }],
        { id: 'link-height', duration: 210, easing: 'cubic-bezier(.2,.8,.2,1)' });
    }
  }
  if (!single) setTimeout(() => { if (state.urlMode === 'batch') $('#urlBatch')?.focus(); }, 60);
}

function bindUrlModes() {
  const seg = $('#urlModeSeg');
  if (seg) seg.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    setUrlMode(b.dataset.umode);
    if (state.urlMode === 'single') { const i = $('#urlInput'); if (i) i.focus(); }
  });
  const bp = $('#btnBatchParse');
  if (bp) bp.onclick = () => runBatchFromText($('#urlBatch').value);
  const ub = $('#urlBatch');
  if (ub) ub.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runBatchFromText(ub.value); }
  });
  const ui = $('#urlInput');
  if (ui) ui.addEventListener('paste', (e) => {
    const txt = (e.clipboardData && e.clipboardData.getData('text')) || '';
    if (!txt) return;
    const links = extractLocalSupportedLinks(txt);
    if (links.length >= 2) {
      e.preventDefault();
      setUrlMode('batch');
      const ta = $('#urlBatch');
      if (ta) { ta.value = txt.trim(); ta.focus(); }
      toast(`检测到 ${links.length} 条视频链接，已切换到批量模式并开始解析`, 'ok');
      runBatchFromText(txt.trim());
    } else if (links.length === 1 && (!ui.value || (ui.selectionStart === 0 && ui.selectionEnd === ui.value.length))) {
      // Only strip share text when replacing the whole field. Keep native editing and URL parameters.
      const raw = txt.trim();
      if (/^BV[0-9A-Za-z]{10}(?:\?\S*)?$/.test(raw) || raw === links[0]) return;
      e.preventDefault();
      ui.value = links[0];
      ui.dispatchEvent(new Event('input', { bubbles: true }));
    }
  });
  const card = document.querySelector('.url-card');
  if (card) {
    ['dragenter', 'dragover'].forEach((ev) => window.addEventListener(ev, (e) => {
      e.preventDefault(); card.classList.add('dragover');
    }));
    ['dragleave', 'dragend'].forEach((ev) => window.addEventListener(ev, (e) => {
      if (ev === 'dragleave' && e.relatedTarget && card.contains(e.relatedTarget)) return;
      card.classList.remove('dragover');
    }));
    window.addEventListener('drop', async (e) => {
      e.preventDefault(); card.classList.remove('dragover');
      const dt = e.dataTransfer;
      let txt = String((dt && (dt.getData('text/plain') || dt.getData('text/uri-list'))) || '').trim();
      const files = dt && dt.files ? Array.from(dt.files) : [];
      if (files.length) {
        for (const f of files.slice(0, 4)) {
          if (/\.(txt|list|m3u8?|csv)$/i.test(f.name) || (f.type && f.type.indexOf('text/') === 0)) {
            if (Number(f.size || 0) > 5 * 1024 * 1024) { toast(`文件「${f.name}」超过 5MB，已跳过`, 'warn'); continue; }
            try {
              const part = await f.text();
              if (txt.length + part.length > 2 * 1024 * 1024) { toast('拖入的文本总大小超过 2MB，已截断', 'warn'); break; }
              txt += '\n' + part;
            } catch (err) { /* ignore */ }
          }
        }
        txt = txt.trim();
      }
      if (!txt) return;
      let ext = null;
      try { ext = await api('extract_batch_links', txt); } catch (_) { ext = null; }
      const urls = (ext && ext.ok && Array.isArray(ext.urls)) ? ext.urls.filter(Boolean) : [];
      if (!urls.length) {
        toast('拖入内容中未识别到支持的视频链接', 'info');
        return;
      }
      switchPage('download');
      if (urls.length > 1) {
        setUrlMode('batch');
        const ta = $('#urlBatch'); if (ta) ta.value = txt;
        toast('已拖入多条链接，开始批量解析', 'ok');
        runBatchFromText(txt);
      } else {
        setUrlMode('single');
        const inp = $('#urlInput'); if (inp) inp.value = urls[0];
        doParse();
      }
    });
  }
}

async function cancelBatchParsing(batchRef) {
  if (!batchRef) return;
  batchRef.canceled = true;
  for (const it of batchRef.items) {
    if (it.status === 'parsing' && it.token) {
      try { api('cancel_parse', it.token); } catch (_) { /* ignore */ }
    }
  }
}

let batchRequest = 0;
async function runBatchFromText(text) {
  const t = String(text || '').trim();
  if (!t) { toast('请先粘贴链接或网页文本', 'warn'); const ta = $('#urlBatch'); if (ta) ta.focus(); return; }
  if (t.length > 2 * 1024 * 1024) { toast('文本超过 2MB，请拆分后再解析', 'warn'); return; }
  const request = ++batchRequest;
  if (state.batch && state.batch.busy) {
    try { await cancelBatchParsing(state.batch); } catch (_) { /* ignore */ }
  }
  let r = null;
  try { r = await api('extract_batch_links', t); } catch (e) { r = null; }
  if (request !== batchRequest) return;
  if (state.parsing) { invalidateSingle(); syncUrlField(); }
  if (!r || !r.ok || !r.urls || !r.urls.length) {
    state.batch = null; renderBatch();
    state.result = null;
    $('#resultArea').innerHTML = '';
    showParseError({ error: (r && r.message) || '没有识别到支持的视频链接。', detail: '' });
    return;
  }
  $('#parseError').classList.add('hidden');
  state.result = null; renderResult();
  state.batchOpts = {
    quality: pickBatchQualityId(state.settings.preferred_quality),
    mode: resolvePreferredMode(true),
    subs: !!state.settings.subtitles,
    sections: '',
  };
  state.batch = {
    items: r.urls.map((u) => ({ url: u, status: 'pending', data: null, error: '', detail: '', errorKind: '', checked: false, token: '' })),
    busy: true, canceled: false, total: r.urls.length, truncated: !!r.truncated, grandTotal: Number(r.total) || r.urls.length,
  };
  const bp = $('#btnBatchParse'); if (bp) bp.disabled = true;
  if (r.truncated) toast(`共识别到 ${r.total} 条链接，仅解析前 ${r.urls.length} 条`, 'warn');
  // This is a new list, so discard the old controls, scroll position and open details.
  $('#batchArea').replaceChildren();
  renderBatch(true);
  const batchRef = state.batch;
  let idx = 0;
  const worker = async () => {
    while (state.batch === batchRef && !batchRef.canceled) {
      const my = idx++;
      if (my >= batchRef.items.length) break;
      const it = batchRef.items[my];
      it.status = 'parsing';
      it.token = `bt${Date.now().toString(36)}_${my}_${Math.random().toString(36).slice(2, 7)}`;
      renderBatch();
      let res = null;
      try { res = await api('parse_url', it.url, it.token); } catch (e) { res = { ok: false, error: '解析异常：' + e, detail: '' }; }
      if (state.batch !== batchRef) return;
      if (batchRef.canceled || (res && res.cancelled)) {
        it.status = 'error'; it.error = '已停止解析'; it.detail = ''; it.checked = false;
        renderBatch();
        continue;
      }
      if (res && res.ok && res.kind === 'video') {
        it.status = 'ok'; it.data = res; it.detail = ''; it.checked = true;
      } else if (res && res.confirm_channel) {
        it.status = 'error'; it.kind = 'channel'; it.error = '请单条打开后点击「解析」';
        it.detail = ''; it.checked = false;
      } else if (res && res.ok && res.kind === 'playlist') {
        it.status = 'error'; it.kind = 'playlist';
        it.error = '合集链接，请用单条解析';
        it.detail = '';
        it.checked = false;
      } else {
        it.status = 'error';
        it.detail = String((res && res.detail) || '').trim();
        it.errorKind = (res && res.error_kind) || '';
        it.error = (res && res.error) || '解析失败';
        it.checked = false;
      }
      renderBatch();
    }
  };
  const n = Math.min(3, batchRef.items.length);
  await Promise.all(Array.from({ length: n }, () => worker()));
  if (state.batch === batchRef) {
    batchRef.busy = false;
    if (bp) bp.disabled = false;
    if (batchRef.canceled) {
      batchRef.items.forEach((it) => { if (it.status === 'pending' || it.status === 'parsing') { it.status = 'error'; it.error = '已停止解析'; it.checked = false; } });
      renderBatch();
      toast('已停止批量解析', 'info');
    } else {
      renderBatch();
      const okN = batchRef.items.filter((x) => x.status === 'ok').length;
      toast(okN ? `批量解析完成：成功 ${okN} 个` : '批量解析完成，但没有解析成功的链接', okN ? 'ok' : 'warn');
    }
  }
}

function batchSubsStats(b) {
  const checkedOk = (b && b.items ? b.items : []).filter((i) => i.status === 'ok' && i.checked);
  const eligible = checkedOk.filter((i) => !(i.data && i.data.has_subtitles === false));
  return { checkedCount: checkedOk.length, eligibleCount: eligible.length, skippedCount: checkedOk.length - eligible.length };
}

function formatBatchErrorText(rawError, detailText) {
  let sub = String(rawError || '').trim() || '解析失败';
  if (!detailText && /请查看下方详情/.test(sub)) {
    sub = sub.replace(/[，,、\s]*请查看下方详情[。.]?/g, '').trim() || '解析失败，请检查链接或稍后重试';
    if (!/[。！？!?.]$/.test(sub)) sub += '。';
  }
  return sub;
}

function computeBatchDownloadUi(b, bo) {
  const mode = (bo && bo.mode) || 'video';
  const stats = batchSubsStats(b);
  if (mode === 'subs') {
    if (stats.checkedCount > 0 && stats.eligibleCount === 0) {
      return {
        disabled: true,
        label: '无可用字幕 (0)',
        title: '所选视频均无可用字幕',
        hint: `当前勾选的 ${stats.checkedCount} 个视频均无可用字幕，无法使用「仅字幕」模式下载`,
      };
    }
    if (stats.skippedCount > 0) {
      return {
        disabled: !!(b && b.busy) || stats.eligibleCount === 0,
        label: `下载所选 (${stats.eligibleCount})`,
        title: `将自动跳过 ${stats.skippedCount} 个无字幕视频`,
        hint: `已勾选中有 ${stats.skippedCount} 个视频无可用字幕，「仅字幕」模式将自动跳过（可下载 ${stats.eligibleCount} 个）`,
      };
    }
    return {
      disabled: !!(b && b.busy) || stats.eligibleCount === 0,
      label: `下载所选 (${stats.eligibleCount})`,
      title: '',
      hint: '',
    };
  }
  return {
    disabled: !!(b && b.busy) || stats.checkedCount === 0,
    label: `下载所选 (${stats.checkedCount})`,
    title: '',
    hint: '',
  };
}

function renderBatch(rebuildControls = false) {
  const box = $('#batchArea');
  if (!box) return;
  const b = state.batch;
  if (!b) {
    box.innerHTML = '';
    const bp = $('#btnBatchParse'); if (bp) bp.disabled = false;
    return;
  }
  const existingCard = $('#batchCard');
  const partial = !!(existingCard && !rebuildControls && box.contains(existingCard));
  const prevList = $('#batchList');
  const prevScroll = prevList ? prevList.scrollTop : 0;
  const openBatchDetails = new Set();
  if (prevList) {
    $$('#batchList .batch-err-detail[open]').forEach((d) => {
      if (d.dataset && d.dataset.bidx !== undefined) openBatchDetails.add(d.dataset.bidx);
    });
  }
  const items = b.items;
  const bo = state.batchOpts || { quality: 'auto', mode: 'video', subs: false, sections: '' };
  state.batchOpts = bo;
  const okCount = items.filter((i) => i.status === 'ok').length;
  const errCount = items.filter((i) => i.status === 'error').length;
  const done = items.filter((i) => i.status === 'ok' || i.status === 'error').length;
  const dlUi = computeBatchDownloadUi(b, bo);
  const qopts = BATCH_QUALITIES.map((q) => `<option value="${q.id}" ${q.id === state.batchOpts.quality ? 'selected' : ''}>${esc(q.label)}</option>`).join('');
  const rows = items.map((it, i) => {
    let statusIcon = '<span class="pl-status">' + ICON.clock + '</span>';
    let sub = '排队等待解析…';
    let title = it.url;
    let thumb = ICON.play;
    let rowActions = '';
    let detailHtml = '';
    let subTag = '';
    if (it.status === 'parsing') {
      statusIcon = '<span class="pl-status"><span class="spinner"></span></span>';
      sub = '正在解析…';
    } else if (it.status === 'ok') {
      statusIcon = '<span class="pl-status ok">' + ICON.check + '</span>';
      const d = it.data || {};
      title = d.title || it.url;
      thumb = safeThumb(d.thumbnail) ? `<img src="${esc(safeThumb(d.thumbnail))}" loading="lazy" data-thumb-err="1" alt="">` : ICON.play;
      const topQ = (d.qualities || []).length ? `最高 ${d.qualities[0].label}` : '';
      sub = [d.uploader, d.duration_text, topQ].filter(Boolean).join(' · ') || '解析成功';
      if (bo.mode === 'subs' && d.has_subtitles === false) {
        subTag = '<span class="mini-tag warn">无可用字幕</span>';
      }
    } else if (it.status === 'error') {
      statusIcon = '<span class="pl-status err">' + ICON.x + '</span>';
      const detailText = String(it.detail || '').trim();
      sub = formatBatchErrorText(it.error, detailText);
      if (detailText) {
        detailHtml = detailBlockHtml('batch-err-detail', '查看技术详情', detailText, ` data-bidx="${i}"`);
      }
      if (it.kind === 'playlist' || it.kind === 'channel') {
        rowActions = `<div class="pl-row-actions"><button type="button" class="btn ghost sm" data-batch-open="${i}">单条打开</button></div>`;
      }
    }
    const selectable = it.status === 'ok';
    const rowTag = selectable ? 'label' : 'div';
    const rowCls = `pl-row ${selectable ? '' : 'disabled'}${detailHtml ? ' has-detail' : ''}`;
    const subHtml = subTag
      ? `<div class="pl-sub-row"><div class="pl-sub" title="${esc(sub)}">${esc(sub)}</div>${subTag}</div>`
      : `<div class="pl-sub ${it.status === 'error' ? 'pl-err' : ''}" title="${esc(sub)}">${esc(sub)}</div>`;
    return `<${rowTag} class="${rowCls}" data-bidx="${i}">
      <input type="checkbox" data-bidx="${i}" ${selectable && it.checked ? 'checked' : ''} ${selectable ? '' : 'disabled'}>
      ${statusIcon}
      <span class="pl-idx">${i + 1}</span>
      <div class="pl-thumb">${thumb}</div>
      <div class="pl-txt">
        <div class="pl-title" title="${esc(title)}">${esc(title)}</div>
        ${subHtml}
        ${detailHtml}
      </div>
      ${rowActions}
    </${rowTag}>`;
  }).join('');
  const stopBtnHtml = b.busy
    ? (b.canceled
      ? '<button type="button" class="btn ghost sm danger" id="btnBatchStop" disabled>正在停止…</button>'
      : '<button type="button" class="btn ghost sm danger" id="btnBatchStop">停止解析</button>')
    : '';
  const nextHtml = `
  <div class="card playlist-card batch-card" id="batchCard">
    <div class="batch-head">
      <div class="batch-head-info">
        <span class="batch-title">批量解析</span>
        <span class="badge">共 ${items.length} 条</span>
        <span class="badge badge-ok">成功 ${okCount}</span>
        ${errCount ? `<span class="badge badge-err">失败 ${errCount}</span>` : ''}
        ${b.truncated ? `<span class="badge" title="单次最多解析 30 条链接">已截断：共 ${b.grandTotal} 条，仅解析前 ${items.length} 条</span>` : ''}
        ${b.busy ? `<span class="badge">解析中 ${done}/${items.length}</span>` : ''}
      </div>
      <div class="batch-head-info">
        ${stopBtnHtml}
        <button type="button" class="btn ghost sm" id="btnBatchSelAll" ${b.busy ? 'disabled' : ''}>全选</button>
        <button type="button" class="btn ghost sm" id="btnBatchSelNone" ${b.busy ? 'disabled' : ''}>取消全选</button>
        <button type="button" class="btn ghost sm" id="btnBatchClose" ${b.busy ? 'disabled' : ''}>清空</button>
      </div>
    </div>
    <div class="opt-row mt-12">
      <div class="opt-group">
        <span class="opt-label">下载模式</span>
        <select class="input" id="batchMode">
          <option value="video" ${bo.mode === 'video' ? 'selected' : ''}>视频</option>
          <option value="audio" ${bo.mode === 'audio' ? 'selected' : ''}>仅音频</option>
          <option value="subs" ${bo.mode === 'subs' ? 'selected' : ''}>仅字幕</option>
          <option value="thumb" ${bo.mode === 'thumb' ? 'selected' : ''}>仅封面</option>
        </select>
      </div>
      <div class="opt-group ${bo.mode === 'video' ? '' : 'hidden'}" id="batchQualityGroup">
        <span class="opt-label">批量清晰度</span>
        <select class="input" id="batchQuality">${qopts}</select>
      </div>
      <div class="opt-group ${bo.mode === 'video' || bo.mode === 'audio' ? '' : 'hidden'}" id="batchSectionGroup">
        <label class="opt-label" for="batchSection">片段 · 多段用逗号分隔</label>
        <input class="input section-input" id="batchSection" placeholder="00:10-00:30, 01:00-01:20" value="${esc(bo.sections || '')}" spellcheck="false">
        <span class="field-err hidden" id="batchSectionErr"></span>
      </div>
      <div class="opt-group ${bo.mode === 'video' ? '' : 'hidden'}" id="batchSubsGroup">
        <span class="opt-label">字幕</span>
        <label class="check check-tall"><input type="checkbox" id="batchSubs" ${bo.subs ? 'checked' : ''}><span>同时下载字幕</span></label>
      </div>
      <div class="result-action">
        <button type="button" class="btn primary big" id="btnBatchDownload" ${dlUi.disabled ? 'disabled' : ''}${dlUi.title ? ` title="${esc(dlUi.title)}"` : ''}>${esc(dlUi.label)}</button>
      </div>
    </div>
    ${outputControls(bo, 'batch')}
    <div class="batch-subs-hint ${dlUi.hint ? '' : 'hidden'}" id="batchSubsHint">${esc(dlUi.hint)}</div>
    <div class="pl-list batch-list" id="batchList">${rows}</div>
  </div>`;
  if (partial && existingCard) {
    // Keep the existing opt-row DOM nodes (and their focus/caret/open dropdowns) untouched.
    const tmp = document.createElement('div');
    tmp.innerHTML = nextHtml;
    const headInfos = existingCard.querySelectorAll('.batch-head > .batch-head-info');
    const nextInfos = tmp.querySelectorAll('.batch-head > .batch-head-info');
    headInfos.forEach((node, i) => { if (nextInfos[i]) node.innerHTML = nextInfos[i].innerHTML; });
    const oldList = existingCard.querySelector('#batchList');
    const nextList = tmp.querySelector('#batchList');
    if (oldList && nextList) oldList.innerHTML = nextList.innerHTML;
    const oldDl = existingCard.querySelector('#btnBatchDownload');
    const nextDl = tmp.querySelector('#btnBatchDownload');
    if (oldDl && nextDl) {
      oldDl.disabled = nextDl.disabled;
      oldDl.textContent = nextDl.textContent;
      if (nextDl.title) oldDl.title = nextDl.title; else oldDl.removeAttribute('title');
    }
    const oldHint = existingCard.querySelector('#batchSubsHint');
    const nextHint = tmp.querySelector('#batchSubsHint');
    if (oldHint && nextHint) {
      oldHint.textContent = nextHint.textContent;
      oldHint.className = nextHint.className;
    }
  } else {
    box.innerHTML = nextHtml;
  }
  const list = $('#batchList');
  if (list) {
    openBatchDetails.forEach((bidx) => {
      const det = list.querySelector(`.batch-err-detail[data-bidx="${bidx}"]`);
      if (det) det.open = true;
    });
    list.scrollTop = prevScroll;
    list.onchange = (e) => {
      const cb = e.target.closest('input[type=checkbox][data-bidx]');
      if (!cb || !state.batch) return;
      const it = state.batch.items[Number(cb.dataset.bidx)];
      if (it && it.status === 'ok') it.checked = cb.checked;
      const ui = computeBatchDownloadUi(state.batch, state.batchOpts);
      const btn = $('#btnBatchDownload');
      if (btn) {
        btn.textContent = ui.label;
        btn.disabled = ui.disabled;
        if (ui.title) btn.title = ui.title; else btn.removeAttribute('title');
      }
      const hint = $('#batchSubsHint');
      if (hint) {
        hint.textContent = ui.hint;
        hint.classList.toggle('hidden', !ui.hint);
      }
    };
  }
  const q = $('#batchQuality');
  bindOutputControls(bo, 'batch');
  if (q) q.onchange = () => { state.batchOpts.quality = q.value || 'auto'; };
  const bm = $('#batchMode');
  if (bm) bm.onchange = () => {
    state.batchOpts.mode = bm.value || 'video';
    renderBatch(true);
    if (state.batchOpts.mode === 'subs' && state.batch) {
      const stats = batchSubsStats(state.batch);
      if (stats.checkedCount > 0 && stats.eligibleCount === 0) {
        toast('所选视频均无可用字幕，无法使用仅字幕模式下载', 'warn');
      } else if (stats.skippedCount > 0) {
        toast(`已选中有 ${stats.skippedCount} 个视频无可用字幕，仅字幕模式下将自动跳过`, 'warn');
      }
    }
  };
  const bs = $('#batchSubs');
  if (bs) bs.onchange = () => { state.batchOpts.subs = bs.checked; };
  const bsec = $('#batchSection');
  if (bsec) {
    const validateBatchSection = () => {
      const raw = bsec.value.trim();
      state.batchOpts.sections = raw;
      const rr = parseSections(raw);
      bsec.classList.toggle('invalid', !rr.ok);
      const err = $('#batchSectionErr');
      if (err) { err.textContent = rr.ok ? '' : rr.msg; err.classList.toggle('hidden', rr.ok); }
    };
    bsec.oninput = validateBatchSection;
    validateBatchSection();
  }
  const stopB = $('#btnBatchStop');
  if (stopB) stopB.onclick = () => {
    if (!state.batch || state.batch.canceled) return;
    stopB.disabled = true;
    stopB.textContent = '正在停止…';
    cancelBatchParsing(state.batch);
  };
  const selAll = $('#btnBatchSelAll');
  if (selAll) selAll.onclick = () => { if (!state.batch || state.batch.busy) return; state.batch.items.forEach((i) => { if (i.status === 'ok') i.checked = true; }); renderBatch(); };
  const selNone = $('#btnBatchSelNone');
  if (selNone) selNone.onclick = () => { if (!state.batch || state.batch.busy) return; state.batch.items.forEach((i) => { if (i.status === 'ok') i.checked = false; }); renderBatch(); };
  const closeB = $('#btnBatchClose');
  if (closeB) closeB.onclick = async () => {
    if (!state.batch || state.batch.busy) return;
    const ok = await appConfirm({ title: '清空批量列表？', message: '将清空当前批量解析结果，不会影响已开始的下载任务。', okText: '清空', danger: true });
    if (!ok) return;
    state.batch = null;
    renderBatch();
  };
  const dl = $('#btnBatchDownload');
  if (dl) dl.onclick = () => queueBatchDownload();
  box.querySelectorAll('[data-batch-open]').forEach((btn) => {
    btn.onclick = (ev) => {
      ev.preventDefault(); ev.stopPropagation();
      const it = state.batch && state.batch.items[Number(btn.dataset.batchOpen)];
      if (!it) return;
      switchPage('download');
      setUrlMode('single');
      const inp = $('#urlInput'); if (inp) inp.value = it.url;
      doParse();
    };
  });
}

async function queueBatchDownload() {
  const b = state.batch;
  if (!b || b.busy) return;
  const bo = state.batchOpts || { quality: 'auto', mode: 'video', subs: false, sections: '' };
  const mode = ['video', 'audio', 'subs', 'thumb'].includes(bo.mode) ? bo.mode : 'video';
  const qsel = BATCH_QUALITIES.find((q) => q.id === (bo.quality || 'auto')) || BATCH_QUALITIES[0];
  let sections = '';
  if ((mode === 'video' || mode === 'audio') && String(bo.sections || '').trim()) {
    const sec = parseSections(bo.sections);
    if (!sec.ok) { toast(sec.msg, 'warn'); return; }
    sections = sec.value;
  }
  const picked = b.items.filter((i) => i.status === 'ok' && i.checked && i.data);
  if (!picked.length) { toast('请先勾选解析成功的视频', 'warn'); return; }
  let effective = picked;
  if (mode === 'subs') {
    const eligible = picked.filter((i) => i.data.has_subtitles !== false);
    const skipped = picked.length - eligible.length;
    if (!eligible.length) {
      toast('所选视频均无可用字幕，无法下载字幕', 'warn');
      return;
    }
    if (skipped > 0) {
      toast(`已跳过 ${skipped} 个无字幕视频`, 'warn');
    }
    effective = eligible;
  }
  const afmt = (state.settings.audio_format || 'mp3').toUpperCase();
  const qualityLabel = mode === 'audio' ? `音频 · ${afmt}` : mode === 'subs' ? '仅字幕' : mode === 'thumb' ? '仅封面' : qsel.label;
  if (sections && effective.some((it) => it.data.is_live)) { toast('直播不能按时间段截取，请先取消勾选直播', 'warn'); return; }
  const items = effective.flatMap((it) => sections.split(',').map((section) => {
    const hasSubs = it.data.has_subtitles !== false;
    return {
      url: it.data.url || it.url,
      title: it.data.title || it.url,
      uploader: it.data.uploader || '',
      thumbnail: it.data.thumbnail || '',
      mode,
      selector: qsel.selector,
      quality_label: qualityLabel + (bo.editing && mode === 'video' && !it.data.is_live ? ' · 剪辑优先' : '') + (section ? ' · ' + section : ''),
      media_id: it.data.media_id, note_ref: it.data.note_ref, height: Number(qsel.id.replace('h', '')) || 0,
      skip_existing: bo.skip !== false, editing: mode === 'video' && !it.data.is_live && !!bo.editing,
      subtitles: mode === 'video' && !!bo.subs && hasSubs,
      has_subtitles: hasSubs,
      sections: section,
      is_live: !!it.data.is_live,
      extractor: it.data.extractor || '',
    };
  }));
  const btn = $('#btnBatchDownload');
  if (btn) btn.disabled = true;
  try {
    const r = await api('start_downloads', items);
    if (r && r.ok) {
      queueSummary(r, items.length);
      pollOnce();
      setTimeout(() => { const jl = $('#jobList'); if (jl && jl.scrollIntoView) jl.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }, 120);
    } else {
      toast((r && (r.error || r.message)) || '加入下载队列失败', 'err');
    }
  } catch (e) {
    toast('加入下载队列失败：' + e, 'err');
  } finally {
    if (btn) {
      const ui = computeBatchDownloadUi(state.batch, state.batchOpts);
      btn.disabled = ui.disabled;
      btn.textContent = ui.label;
    }
  }
}

/* ============================================================
   Foreground-only clipboard detector (IDM-like "download this link?")
   ============================================================ */
let clipTimer = null;
let clipBusy = false;
let clipPromptOpen = false;
let clipCurrent = null;

function startClipboardWatch() {
  if (clipTimer) clearInterval(clipTimer);
  clipTimer = setInterval(clipTick, 1100);
  window.addEventListener('focus', () => { setTimeout(clipTick, 420); });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') setTimeout(clipTick, 420); });
}

async function clipTick() {
  if (clipPromptOpen || clipBusy) return;
  if (state.settings.clipboard_watch === false) return;
  // Only watch while our own window is open, visible and focused — never in the background.
  if (document.visibilityState !== 'visible' || !document.hasFocus()) return;
  if (anyModalOpen() || state.parsing) return;
  if (state.batch && state.batch.busy) return;
  clipBusy = true;
  let r = null;
  try { r = await api('clipboard_peek'); } catch (e) { r = null; }
  clipBusy = false;
  if (!r || !r.ok || !r.urls || !r.urls.length) return;
  if (!document.hasFocus() || document.visibilityState !== 'visible') return;
  if (anyModalOpen() || state.parsing || state.settings.clipboard_watch === false) return;
  if (state.batch && state.batch.busy) return;
  if (r.urls.length === 1) {
    const u = r.urls[0];
    if ((($('#urlInput') || {}).value || '').trim() === u) return;
    if (state.result && state.result.url === u) return;
  }
  if (state.batch && r.urls.every((u) => state.batch.items.some((it) => it.url === u || (it.data && it.data.url === u)))) return;
  showClipPrompt(r);
}

function showClipPrompt(data) {
  clipCurrent = data;
  clipPromptOpen = true;
  const plat = data.platform || {};
  const ico = $('#clipIco');
  const logo = safeLogo(plat.logo);
  if (logo) ico.innerHTML = `<span class="clip-logo"><img class="logo-img" src="logos/${esc(logo)}" alt=""></span>`;
  else ico.innerHTML = `<span class="clip-logo clip-logo-generic">${ICON.link}</span>`;
  const multi = data.count > 1;
  $('#clipTitle').textContent = multi ? `检测到剪贴板中的 ${data.count} 个视频链接` : '检测到剪贴板中的视频链接';
  const shown = multi
    ? data.urls.slice(0, 3).join('\n') + (data.count > 3 ? `\n… 以及另外 ${data.count - 3} 个链接` : '')
    : data.urls[0];
  $('#clipLink').textContent = shown;
  $('#clipLink').title = data.urls.join('\n');
  const srcTxt = plat.name ? `${plat.name} 链接` : '视频链接';
  $('#clipSub').textContent = multi ? `${data.count} 个链接 · 批量解析？` : `${srcTxt} · 立即解析？`;
  const go = $('#btnClipGo');
  if (go) go.textContent = multi ? `批量解析 (${data.count})` : '立即解析';
  const m = $('#clipModal');
  pushModal(m, go);
}

function closeClipPrompt(mode) {
  const modeStr = mode === true ? 'ignore' : (mode === 'ignore' || mode === 'handled' || mode === 'session' ? mode : '');
  if (modeStr && clipCurrent && clipCurrent.sig) {
    try { api('clipboard_dismiss', clipCurrent.sig, clipCurrent.urls || [], modeStr); } catch (e) { /* ignore */ }
  }
  clipPromptOpen = false;
  clipCurrent = null;
  const el = $('#clipModal');
  popModal(el);
}

function clipAccept() {
  const data = clipCurrent;
  closeClipPrompt('handled');
  if (!data || !data.urls || !data.urls.length) return;
  switchPage('download');
  if (data.count > 1) {
    setUrlMode('batch');
    const ta = $('#urlBatch');
    if (ta) ta.value = data.urls.join('\n');
    runBatchFromText(data.urls.join('\n'));
  } else {
    setUrlMode('single');
    const inp = $('#urlInput');
    if (inp) inp.value = data.urls[0];
    doParse(channelShare(data.urls[0]));
  }
}

function bindClipboard() {
  const go = $('#btnClipGo'); if (go) go.onclick = () => clipAccept();
  const ig = $('#btnClipIgnore'); if (ig) ig.onclick = () => closeClipPrompt('ignore');
  const cl = $('#btnClipClose'); if (cl) cl.onclick = () => closeClipPrompt('session');
  const m = $('#clipModal');
  if (m) m.addEventListener('click', (e) => { if (e.target.id === 'clipModal') closeClipPrompt('session'); });
}

/* ============================================================
   Cloud self-update (GitHub manifest + notification popup)
   ============================================================ */
function appVersion() { return (state.boot && state.boot.app && state.boot.app.version) || ''; }
function updatePhaseActive() { return ['checking', 'downloading', 'verifying', 'extracting', 'ready', 'applying'].includes(state.updatePhase); }

function setUpdateProgressUI(percent, msg, visible) {
  const p = $('#appUpdateProgress');
  if (p) p.classList.toggle('hidden', !visible);
  const bar = $('#appUpdateBar');
  if (bar && typeof percent === 'number') bar.style.width = Math.max(0, Math.min(100, percent)) + '%';
  const m = $('#appUpdateMsg');
  if (m && msg) m.textContent = msg;
  const mp = $('#updModalProgress');
  if (mp) mp.classList.toggle('hidden', !visible);
  const mbar = $('#updModalBar');
  if (mbar && typeof percent === 'number') mbar.style.width = Math.max(0, Math.min(100, percent)) + '%';
  const mm = $('#updModalMsg');
  if (mm && msg) mm.textContent = msg;
}

function renderUpdateModalBody(info = state.updateInfo) {
  if (!info) return;
  const nv = $('#updNewVer'); if (nv) nv.textContent = 'v' + (info.latest || '');
  const ov = $('#updOldVer'); if (ov) ov.textContent = '当前 v' + appVersion();
  const pub = $('#updPub');
  if (pub) pub.textContent = info.published_at ? `发布于 ${info.published_at}${info.update_size ? ' · 更新包 ' + humanBytes(info.update_size) : ''}` : '';
  const ul = $('#updNotes');
  if (ul) ul.innerHTML = (Array.isArray(info.notes) ? info.notes : []).map((n) => `<li>${esc(n)}</li>`).join('') || '<li>常规优化与问题修复</li>';
  const later = $('#btnUpdLater'); const now = $('#btnUpdNow'); const closeB = $('#btnUpdClose');
  const active = updatePhaseActive() && state.updatePhase !== 'ready';
  if (later) later.disabled = active;
  if (closeB) closeB.disabled = active;
  if (now) {
    now.disabled = active || state.updatePhase === 'ready';
    now.textContent = state.updatePhase === 'ready' ? '正在重启…' : (active ? '更新中…' : '立即更新');
  }
}

function renderUpdateSection() {
  const cur = appVersion();
  const tag = $('#appVerTag'); if (tag) tag.textContent = 'v' + cur;
  const info = state.updateInfo;
  const status = $('#appUpdateStatus');
  const btnCheck = $('#btnCheckUpdate');
  const btnDo = $('#btnDoUpdate');
  const btnClearSkip = $('#btnClearSkip');
  const notesBox = $('#appUpdateNotes');
  const skippedNow = !!(info && info.ok && info.has_update && state.settings.update_skipped_version === info.latest);
  const navUpd = $('#navUpdateBadge');
  if (navUpd) {
    const showBadge = !!(info && info.ok && info.has_update && !skippedNow);
    navUpd.classList.toggle('hidden', !showBadge);
    if (showBadge) navUpd.title = `发现新版本 v${info.latest}`;
    else navUpd.removeAttribute('title');
  }
  if (btnClearSkip) btnClearSkip.classList.toggle('hidden', !state.settings.update_skipped_version);
  if (status) {
    if (state.updateChecking) status.textContent = '正在检查 GitHub 上的最新版本…';
    else if (updatePhaseActive() && state.updateState) status.textContent = state.updateState.message || '正在更新…';
    else if (info && info.ok && info.has_update) status.textContent = skippedNow ? `发现新版本 v${info.latest}（已跳过自动提醒）` : `发现新版本 v${info.latest}`;
    else if (info && info.ok) status.textContent = `已是最新 v${cur}`;
    else if (info && !info.ok) status.textContent = '检查更新失败，稍后重试';
    else status.textContent = '自动检查更新';
  }
  if (btnCheck) {
    btnCheck.disabled = state.updateChecking || updatePhaseActive();
    btnCheck.textContent = state.updateChecking ? '检查中…' : '检查更新';
  }
  if (btnDo) btnDo.classList.toggle('hidden', !(info && info.ok && info.has_update));
  if (notesBox) {
    if (info && info.ok && info.has_update && Array.isArray(info.notes) && info.notes.length) {
      notesBox.classList.remove('hidden');
      notesBox.innerHTML = '<div class="upd-notes-title">更新内容</div>' + info.notes.map((n) => `<div class="upd-note-line">• ${esc(n)}</div>`).join('');
    } else {
      notesBox.classList.add('hidden');
      notesBox.innerHTML = '';
    }
  }
  if (state.updModalOpen) renderUpdateModalBody();
}

function openUpdateModal(info) {
  if (info) state.updateInfo = info;
  const eff = info || state.updateInfo;
  state.pendingUpdateModal = null;
  if (eff && eff.latest) state.autoNotifiedVersion = eff.latest;
  state.updModalOpen = true;
  const title = $('#updModalTitle');
  if (title) title.textContent = `发现新版本 v${(eff && eff.latest) || ''}`;
  renderUpdateModalBody(eff);
  const m = $('#updateModal');
  pushModal(m, $('#btnUpdNow'));
}

let pendingUpdateTimer = null;
function flushPendingUpdateModal() {
  const pending = state.pendingUpdateModal;
  if (!pending) return;
  const ver = String(pending.latest || '');
  if (!pending.has_update || !ver || state.settings.update_skipped_version === ver || state.autoNotifiedVersion === ver) {
    state.pendingUpdateModal = null;
    return;
  }
  if (anyModalOpen() || updatePhaseActive() || pendingUpdateTimer) return;
  pendingUpdateTimer = setTimeout(() => {
    pendingUpdateTimer = null;
    const p = state.pendingUpdateModal;
    if (!p || !p.has_update) return;
    const pv = String(p.latest || '');
    if (!pv || state.settings.update_skipped_version === pv || state.autoNotifiedVersion === pv) {
      state.pendingUpdateModal = null;
      return;
    }
    if (anyModalOpen() || updatePhaseActive()) return;
    state.pendingUpdateModal = null;
    openUpdateModal(p);
  }, 350);
}

function closeUpdateModal(permanent) {
  if (updatePhaseActive()) return;
  if (permanent === true && state.updateInfo && state.updateInfo.latest) {
    setSetting('update_skipped_version', state.updateInfo.latest, { silent: true });
    toast(`已跳过 v${state.updateInfo.latest}，不再自动提醒`, 'ok');
  }
  state.updModalOpen = false;
  const m = $('#updateModal');
  popModal(m);
  renderUpdateSection();
}

async function checkAppUpdate(manual) {
  if (state.updateChecking || updatePhaseActive()) return;
  state.updateChecking = true;
  state.lastUpdateCheckAt = Date.now();
  renderUpdateSection();
  let res = null;
  try { res = await api('check_update', !!manual); } catch (e) { res = { ok: false, message: '检查更新失败：' + e }; }
  state.updateChecking = false;
  if (res && res.ok) {
    state.updateInfo = res;
    state.updateRetry = 0;
    renderUpdateSection();
    if (manual) toast(res.has_update ? `发现新版本 v${res.latest}` : `已是最新版本 v${res.current}`, 'ok');
    const skipped = state.settings.update_skipped_version === res.latest;
    const alreadyNotified = !!(res.latest && state.autoNotifiedVersion === res.latest);
    if (res.has_update) {
      if (manual) {
        openUpdateModal(res);
      } else if (!skipped && !alreadyNotified) {
        if (!anyModalOpen()) openUpdateModal(res);
        else state.pendingUpdateModal = res;
      } else if (skipped) {
        state.pendingUpdateModal = null;
      }
    } else {
      state.pendingUpdateModal = null;
    }
  } else {
    state.updateInfo = res;
    renderUpdateSection();
    if (manual) toast((res && res.message) || '检查更新失败', 'err');
    else if (state.settings.auto_check_update !== false) {
      state.updateRetry = (state.updateRetry || 0) + 1;
      if (state.updateRetry <= 3) {
        setTimeout(() => {
          if (state.settings.auto_check_update !== false && !state.updateChecking && !updatePhaseActive()) checkAppUpdate(false);
        }, 25000);
      }
    }
  }
}

function stopUpdatePolling() {
  if (state.updPoll) { clearInterval(state.updPoll); state.updPoll = null; }
}

function updatePollTick() {
  if (!state.updPoll) return;
  api('update_poll').then((st) => {
    if (!st || !state.updPoll) return;
    state.updateState = st;
    state.updatePhase = st.phase || 'idle';
    const pct = typeof st.percent === 'number' ? st.percent : 0;
    const msg = st.message || '';
    if (state.updatePhase === 'downloading') {
      const line = (st.total && st.downloaded)
        ? `正在下载 v${st.version || ''} 更新包… ${pct}%（${humanBytes(st.downloaded)} / ${humanBytes(st.total)}）`
        : `正在下载 v${st.version || ''} 更新包… ${pct}%`;
      setUpdateProgressUI(pct, line, true);
      renderUpdateModalBody();
    } else if (state.updatePhase === 'checking' || state.updatePhase === 'verifying' || state.updatePhase === 'extracting') {
      setUpdateProgressUI(state.updatePhase === 'checking' ? 0 : 100, msg, true);
      renderUpdateModalBody();
    } else if (state.updatePhase === 'ready') {
      stopUpdatePolling();
      setUpdateProgressUI(100, msg || '更新已就绪，正在重启应用并完成更新…', true);
      renderUpdateSection();
      setTimeout(() => { applyAppUpdate(); }, 800);
    } else if (state.updatePhase === 'error' || state.updatePhase === 'uptodate') {
      stopUpdatePolling();
      const isErr = state.updatePhase === 'error';
      state.updatePhase = isErr ? 'error' : 'idle';
      setUpdateProgressUI(0, isErr ? (msg || '更新失败') : '', isErr);
      renderUpdateSection();
      renderUpdateModalBody();
      toast(msg || (isErr ? '更新失败' : '已是最新版本'), isErr ? 'err' : 'ok');
    }
  }).catch(() => {});
}

async function startAppUpdate(force = false) {
  if (updatePhaseActive()) return;
  if (!state.updateInfo || !state.updateInfo.has_update) { toast('当前没有可用更新', 'warn'); return; }
  if (!force) {
    const active = (state.jobs || []).filter((j) => ['running', 'queued'].includes(j.status)).length;
    if (active > 0) {
      const ok = await appConfirm({
        title: '有下载任务正在进行',
        message: `继续更新会暂停并中断当前 ${active} 个下载任务。确定立即更新吗？`,
        okText: '仍要更新', danger: true,
      });
      if (!ok) return;
      force = true;
    }
  }
  state.updatePhase = 'checking';
  state.updateState = { phase: 'checking', message: '正在准备更新…' };
  setUpdateProgressUI(0, '正在准备更新…', true);
  renderUpdateSection();
  renderUpdateModalBody();
  let r = null;
  try { r = await api('start_update', !!force); } catch (e) { r = { ok: false, message: '启动更新失败：' + e }; }
  if (!r || !r.ok) {
    state.updatePhase = 'idle';
    setUpdateProgressUI(0, '', false);
    renderUpdateSection();
    renderUpdateModalBody();
    toast((r && r.message) || '启动更新失败', 'err');
    return;
  }
  stopUpdatePolling();
  state.updPoll = setInterval(updatePollTick, 500);
  updatePollTick();
}

async function applyAppUpdate() {
  let r = null;
  try { r = await api('apply_update'); } catch (e) { r = { ok: false, message: '应用更新失败：' + e }; }
  if (r && r.ok) {
    state.updatePhase = 'applying';
    setUpdateProgressUI(100, '更新完成，正在重启应用…', true);
  } else {
    state.updatePhase = 'error';
    state.updateState = { phase: 'error', message: (r && r.message) || '应用更新失败' };
    setUpdateProgressUI(0, state.updateState.message, true);
    renderUpdateSection();
    renderUpdateModalBody();
    toast((r && r.message) || '应用更新失败', 'err');
  }
}

function bindUpdateUI() {
  const bc = $('#btnCheckUpdate'); if (bc) bc.onclick = () => checkAppUpdate(true);
  const bd = $('#btnDoUpdate');
  if (bd) bd.onclick = () => {
    if (!state.updateInfo) return;
    if (!state.updModalOpen) openUpdateModal(state.updateInfo);
    startAppUpdate();
  };
  const now = $('#btnUpdNow'); if (now) now.onclick = () => startAppUpdate();
  const later = $('#btnUpdLater'); if (later) later.onclick = () => closeUpdateModal(false);
  const skip = $('#btnUpdSkip'); if (skip) skip.onclick = () => closeUpdateModal(true);
  const cl = $('#btnUpdClose'); if (cl) cl.onclick = () => closeUpdateModal(false);
  const cs = $('#btnClearSkip');
  if (cs) cs.onclick = async () => {
    const ok = await setSetting('update_skipped_version', '', { silent: true });
    if (ok) { toast('已恢复该版本的自动更新提醒', 'ok'); renderUpdateSection(); }
  };
  const m = $('#updateModal');
  if (m) m.addEventListener('click', (e) => { if (e.target.id === 'updateModal') closeUpdateModal(false); });
  const au = $('#setAutoUpdate');
  if (au) au.onchange = () => setSetting('auto_check_update', au.checked, { silent: false });
}

/* ============================================================
   v2.3.0 additions: job tools, close modal, settings extras,
   login profiles / health, shortcuts helpers
   ============================================================ */
function changeJobView() {
  const box = $('#jobList');
  const animate = box.animate && !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const first = animate && box.dataset.taskView;
  renderJobs();
  if (animate && box.dataset.taskView !== first) {
    box.getAnimations().filter(a => a.id === 'view-change').forEach(a => a.cancel());
    box.animate([{ opacity: .55, transform: 'translateY(5px)' }, { opacity: 1, transform: 'none' }],
      { id: 'view-change', duration: 180, easing: 'cubic-bezier(.2,.8,.2,1)' });
  }
}

function bindJobTools() {
  const seg = $('#jobFilterSeg');
  if (seg && !seg._boundFilter) {
    seg._boundFilter = true;
    seg.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      state.jobFilter = b.dataset.jfilter || 'all';
      if (state.activePage !== 'download') switchPage('download');
      if (state.jobFilter === 'all') {
        state.jobQuery = '';
        $('#jobSearch').value = '';
      }
      changeJobView();
      $('#taskBar').scrollIntoView?.({ block: 'start' });
    });
  }
  $('#resetJobFilter').onclick = () => {
    state.jobFilter = 'all';
    changeJobView();
  };
  $$('[data-view]').forEach((btn) => {
    btn.onclick = () => {
      state.jobView = btn.dataset.view;
      if (state.jobView === 'board') state.jobFilter = 'all';
      changeJobView();
    };
  });
  const js = $('#jobSearch');
  if (js && !js._boundSearch) {
    js._boundSearch = true;
    js.addEventListener('input', () => {
      state.jobQuery = js.value || '';
      renderJobs();
    });
  }
  const bar = document.querySelector('.jobs-toolbar');
  if (bar && !bar._boundBulk) {
    bar._boundBulk = true;
    const menu = bar.querySelector('.bulk-menu');
    document.addEventListener('pointerdown', (e) => {
      if (menu.open && !menu.contains(e.target)) menu.open = false;
    });
    menu.addEventListener('focusout', (e) => {
      if (e.relatedTarget && !menu.contains(e.relatedTarget)) menu.open = false;
    });
    menu.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && menu.open) {
        menu.open = false;
        menu.querySelector('summary').focus();
        e.stopPropagation();
      }
    });
    bar.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-bulk]');
    if (!b || b.disabled) return;
    let r = null;
    menu.open = false;
    const ids = visibleJobs().filter(canBulk[b.dataset.bulk]).map((j) => j.id);
    if (!ids.length) return;
    const pausing = b.dataset.bulk === 'pause_all';
    if (pausing) {
      state.pausingAll = true;
      updateBulkButtons(visibleJobs());
    }
    b.disabled = true;
    try { r = await api('bulk_job_action', b.dataset.bulk, ids); } catch (err) { r = { ok: false, message: '批量操作失败：' + err }; }
    if (pausing) {
      await pollOnce();
      state.pausingAll = false;
    }
    updateBulkButtons(visibleJobs());
    if (r && r.ok === false) {
      toast(r.message || r.error || '批量操作失败', 'err');
      pollOnce();
      return;
    }
    const n = (r && r.count) || 0;
    const label = { pause_all: '已暂停', resume_all: '已继续', retry_failed: '已重新排队', clear_failed: '已清除失败任务', clear_canceled: '已清除已取消任务', clear_finished: '已清除完成任务' }[b.dataset.bulk] || '已处理';
    if (n) toast(`${label} ${n} 个`, 'ok');
    if (!pausing) pollOnce();
    });
  }
}

/* ---------- in-app confirmation dialog ---------- */
let confirmOpen = false;
let confirmResolve = null;
function appConfirm(opts = {}) {
  const m = $('#confirmModal');
  if (!m) return Promise.resolve(window.confirm(opts.message || opts.title || '确认？'));
  return new Promise((resolve) => {
    confirmOpen = true;
    confirmResolve = resolve;
    const t = $('#confirmTitle'); if (t) t.textContent = opts.title || '请确认';
    const msg = $('#confirmMsg'); if (msg) msg.textContent = opts.message || '';
    const ok = $('#btnConfirmOk');
    if (ok) {
      ok.textContent = opts.okText || '确定';
      ok.classList.add('primary');
      ok.classList.toggle('danger-solid', !!opts.danger);
    }
    pushModal(m, ok);
  });
}
function resolveConfirm(val) {
  const m = $('#confirmModal');
  confirmOpen = false;
  const fn = confirmResolve;
  confirmResolve = null;
  popModal(m);
  if (fn) fn(!!val);
}
function bindConfirm() {
  const ok = $('#btnConfirmOk'); if (ok) ok.onclick = () => resolveConfirm(true);
  const ca = $('#btnConfirmCancel'); if (ca) ca.onclick = () => resolveConfirm(false);
  const m = $('#confirmModal');
  if (m) m.addEventListener('click', (e) => { if (e.target.id === 'confirmModal') resolveConfirm(false); });
}

let closeModalOpen = false;
function openCloseModal() {
  const m = $('#closeModal');
  if (!m) return;
  const active = (state.jobs || []).filter(canBulk.pause_all).length;
  const title = m.querySelector('.clip-title');
  if (title) title.textContent = active ? '下载还在进行' : '退出 yt-dlp？';
  const quit = $('#btnCloseQuit');
  if (quit) quit.textContent = active ? '暂停并退出' : '退出程序';
  const sub = $('#closeSub');
  if (sub) sub.textContent = active
    ? `${active} 个任务进行中。最小化到托盘后继续下载，暂停并退出会保留临时文件。`
    : '最小化到托盘可在后台运行。选择退出程序会完全关闭 yt-dlp。';
  closeModalOpen = true;
  pushModal(m, $('#btnCloseTray'));
}
function closeCloseModal() {
  const m = $('#closeModal');
  closeModalOpen = false;
  popModal(m);
}
function bindCloseModal() {
  const m = $('#closeModal');
  if (!m) return;
  const ca = $('#btnCloseCancel'); if (ca) ca.onclick = () => closeCloseModal();
  const cx = $('#btnCloseX'); if (cx) cx.onclick = () => closeCloseModal();
  const tray = $('#btnCloseTray');
  if (tray) tray.onclick = async () => {
    closeCloseModal();
    try {
      const r = await api('close_action', 'tray');
      if (r && typeof r === 'object' && r.ok === false) toast(r.message || r.error || '最小化到托盘失败', 'err');
    } catch (e) {
      toast('最小化到托盘失败：' + e, 'err');
    }
  };
  const qu = $('#btnCloseQuit');
  if (qu) qu.onclick = async () => {
    closeCloseModal();
    try {
      const r = await api('close_action', 'quit');
      if (r && typeof r === 'object' && r.ok === false) toast(r.message || r.error || '退出失败', 'err');
    } catch (e) {
      toast('退出失败：' + e, 'err');
    }
  };
  window.__onCloseRequest = () => openCloseModal();
}

async function renderLoginProfiles() {
  const box = $('#loginProfiles');
  if (!box) return;
  let r = null;
  const revision = accountRevision;
  try { r = await api('login_profiles'); } catch (e) { r = null; }
  if (revision !== accountRevision) return;
  const plats = (r && r.platforms) || [];
  if (!plats.length) { box.innerHTML = ''; return; }
  box.innerHTML = plats.map((p) => {
    const active = p.profiles.find((x) => x.active) || p.profiles[0];
    return `<div class="lp-row"><span class="lp-plat">${esc(p.platform)}</span><select class="input lp-sel" data-lp-plat="${esc(p.platform)}">${p.profiles.map((x) => `<option value="${esc(x.id)}" ${x.id === active.id ? 'selected' : ''}>${esc(x.label)}${x.saved_at ? ' · ' + esc(x.saved_at) : ''}</option>`).join('')}</select><button type="button" class="btn ghost sm danger" data-lp-del="${esc(p.platform)}">删除</button></div>`;
  }).join('');
  $$('#loginProfiles .lp-sel').forEach((sel) => {
    sel.dataset.prev = sel.value;
    sel.onchange = async () => {
      const want = sel.value;
      sel.disabled = true;
      const row = sel.closest('.lp-row');
      const delBtn = row && row.querySelector('[data-lp-del]');
      if (delBtn) delBtn.disabled = true;
      let rr = null;
      try { rr = await api('switch_profile', sel.dataset.lpPlat, want); } catch (e) { rr = { ok: false, message: '切换失败：' + e }; }
      if (rr && rr.ok) {
        if (rr.settings) state.settings = rr.settings;
        if (rr.overview) state.loginInfo = rr.overview;
        invalidateLoginHealth();
        renderLoginStatus();
        renderPlatforms();
        await renderLoginProfiles();
        toast('已切换账号', 'ok');
      } else {
        sel.value = sel.dataset.prev || '';
        sel.disabled = false;
        if (delBtn) delBtn.disabled = false;
        toast((rr && (rr.message || rr.error)) || '切换失败', 'err');
      }
    };
  });
  $$('#loginProfiles [data-lp-del]').forEach((b) => {
    b.onclick = async () => {
      const row = b.closest('.lp-row');
      const sel = row && row.querySelector('select');
      const targetId = sel ? sel.value : '';
      if (!targetId) return;
      const label = sel && sel.selectedOptions && sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : targetId;
      const ok = await appConfirm({
        title: `删除 ${b.dataset.lpDel} 账号？`,
        message: `将删除该平台保存的账号档案「${label}」，删除后需要重新登录。`,
        okText: '删除账号', danger: true,
      });
      if (!ok) return;
      let rr = null;
      try { rr = await api('delete_profile', b.dataset.lpDel, targetId); } catch (e) { rr = { ok: false, message: '删除失败：' + e }; }
      if (rr && rr.ok) {
        if (rr.settings) state.settings = rr.settings;
        if (rr.overview) state.loginInfo = rr.overview;
        invalidateLoginHealth();
        renderLoginStatus();
        renderPlatforms();
        await renderLoginProfiles();
        toast('已删除账号', 'ok');
      } else {
        toast((rr && (rr.message || rr.error)) || '删除失败', 'err');
      }
    };
  });
}

async function checkLoginHealth() {
  const request = ++healthRequest;
  const out = $('#loginHealth');
  if (out) { out.className = 'hint-inline'; out.textContent = '检查中…'; }
  let r = null;
  try { r = await api('check_login_health'); } catch (e) { r = null; }
  if (request !== healthRequest) return;
  if (!r || !r.ok) {
    state.health = {};
    renderLoginStatus();
    renderPlatforms();
    if (out) { out.className = 'hint-inline err'; out.textContent = '检查失败（已清除旧的验证标记）'; }
    toast('检查登录态失败', 'err');
    return;
  }
  const plats = r.platforms || {};
  state.health = plats;
  const keys = Object.keys(plats);
  renderLoginStatus();
  renderPlatforms();
  if (!keys.length) {
    if (out) { out.className = 'hint-inline'; out.textContent = '未识别到已保存 Cookie 的平台'; }
    toast('未识别到已保存 Cookie 的平台', 'warn');
    return;
  }
  const expired = keys.filter((k) => plats[k].checked && plats[k].valid === false);
  const verified = keys.filter((k) => plats[k].checked && plats[k].valid === true);
  const failed = keys.filter((k) => !plats[k].checked && plats[k].reason === 'network');
  const unchecked = keys.filter((k) => !plats[k].checked && plats[k].reason !== 'network');
  const accounts = verified.map((k) => plats[k].account || k);
  const parts = [];
  let cls = 'hint-inline';
  if (expired.length) { cls += ' err'; parts.push('已失效/过期：' + expired.join('、')); }
  if (verified.length) { cls += ' ok'; parts.push('已验证有效：' + (accounts.join('、') || verified.join('、'))); }
  if (failed.length) { cls += ' err'; parts.push('在线校验失败（网络）：' + failed.join('、')); }
  if (unchecked.length) parts.push('已保存未验证（暂不支持在线校验）：' + unchecked.join('、'));
  const txt = parts.join(' · ');
  if (out) { out.className = cls; out.textContent = txt; }
  const toastType = expired.length || failed.length ? 'err' : (verified.length ? 'ok' : 'warn');
  toast(txt, toastType);
}

function bindExtraSettings() {
  const setSelChange = (id, key, fallback) => {
    const el = $(id);
    if (el) el.onchange = () => setSetting(key, el.value || fallback || '', { silent: false });
  };
  setSelChange('#setPreferredMode', 'preferred_mode', 'video');
  setSelChange('#setPreferredQuality', 'preferred_quality', 'best');
  setSelChange('#setRateLimit', 'rate_limit', '');
  const ft = $('#setFilename');
  if (ft) ft.onchange = () => setSetting('filename_template', ft.value.trim() || '%(uploader).40B - %(title).150B.%(ext)s', { silent: false });
  const sl = $('#setSubLangs');
  if (sl) sl.onchange = () => setSetting('sub_langs', sl.value.trim() || 'zh.*,en.*', { silent: false });
  const chk = (id, key) => {
    const el = $(id);
    if (el) el.onchange = () => setSetting(key, el.checked, { silent: false });
  };
  chk('#setAutoRetry', 'auto_retry');
  chk('#setEmbedSubs', 'embed_subs');
  const dp = $('#btnDetectProxy');
  if (dp) dp.onclick = async () => {
    const out = $('#proxyResult');
    let r = null;
    try { r = await api('detect_system_proxy'); } catch (e) { r = { ok: false, message: '读取失败：' + e }; }
    if (r && r.ok && r.proxy) {
      const inp = $('#setProxy');
      if (inp) { inp.value = r.proxy; inp.classList.remove('invalid'); }
      const saved = await setSetting('proxy', r.proxy, { silent: true });
      if (!saved) {
        if (out) { out.className = 'hint-inline err'; out.textContent = '系统代理未能保存，已保留原设置'; }
        return;
      }
      if (out) { out.className = 'hint-inline ok'; out.textContent = r.message || ('已填入 ' + r.proxy); }
      if (saved) toast('已读取并填入系统代理', 'ok');
    } else if (r && r.ok && r.mode === 'tun') {
      if (out) { out.className = 'hint-inline ok'; out.textContent = r.message || '检测到 TUN 透明代理'; }
      toast(r.message || '检测到 TUN 透明代理，无需填写代理', 'ok');
    } else {
      if (out) { out.className = 'hint-inline'; out.textContent = (r && r.message) || '未检测到系统代理'; }
      toast((r && r.message) || '未检测到正在启用的 Windows 系统代理', 'warn');
    }
  };
  const tp = $('#btnTestProxy');
  if (tp) tp.onclick = async () => {
    const out = $('#proxyResult');
    if (out) { out.className = 'hint-inline'; out.textContent = '双路测速中…'; }
    let r = null;
    const draft = (($('#setProxy') || {}).value || '').trim();
    try { r = await api('test_proxy', draft ? draft : null); } catch (e) { r = null; }
    if (out) {
      out.className = 'hint-inline ' + (r && r.ok ? 'ok' : 'err');
      out.textContent = (r && r.message) || '测试失败';
    }
  };
  const health = $('#btnCheckHealth');
  if (health) health.onclick = () => checkLoginHealth();
  const testCk = $('#btnTestCookies');
  if (testCk) testCk.onclick = async () => {
    let r = null;
    try { r = await api('test_cookies'); } catch (e) { r = { ok: false, message: '测试失败：' + e }; }
    toast((r && r.message) || '测试完成', r && r.ok ? (r.verified ? 'ok' : 'warn') : 'err');
  };
  const isCanceledResp = (r) => !!(r && (r.canceled || String(r.message || '').trim() === '已取消'));
  const clipReset = $('#btnClipReset');
  if (clipReset) clipReset.onclick = async () => {
    let r = null;
    try { r = await api('clipboard_clear_ignored'); } catch (e) { r = { ok: false, message: '恢复剪贴板提醒失败：' + e }; }
    if (r && r.ok === false) toast(r.message || r.error || '恢复剪贴板提醒失败', 'err');
    else toast((r && r.message) || '已恢复剪贴板链接提醒', 'ok');
  };
  const cc = $('#btnCleanCache');
  if (cc) cc.onclick = async () => {
    let r = null;
    try { r = await api('cleanup_cache'); } catch (e) { r = { ok: false, message: '清理缓存失败：' + e }; }
    if (r && r.ok) toast(r.message || '缓存已清理', 'ok');
    else toast((r && (r.message || r.error)) || '清理缓存失败', 'err');
  };
  const ed = $('#btnExportDiagnostics');
  if (ed) ed.onclick = async () => {
    let r = null;
    try { r = await api('export_diagnostics'); } catch (e) { r = { ok: false, message: '导出诊断包失败：' + e }; }
    if (r && r.ok) toast(r.message || '诊断包已导出（已脱敏）', 'ok');
    else if (isCanceledResp(r)) toast(r.message || '已取消', 'warn');
    else toast((r && (r.message || r.error)) || '导出诊断包失败', 'err');
  };
  const pt = $('#btnPinTaskbar');
  if (pt) pt.onclick = async () => {
    let r = null;
    try { r = await api('pin_taskbar'); } catch (e) { r = { ok: false, message: '固定到任务栏失败：' + e }; }
    if (r && r.ok) toast(r.message || '操作完成', r.pinned ? 'ok' : 'warn');
    else toast((r && (r.message || r.error)) || '固定到任务栏失败', 'err');
  };
  const uc = $('#btnUpdateCore');
  if (uc) uc.onclick = () => updateCoreNow(uc);
  const es = $('#btnExportSettings');
  if (es) es.onclick = async () => {
    let r = null;
    try { r = await api('export_settings'); } catch (e) { r = { ok: false, message: '导出设置失败：' + e }; }
    if (r && r.ok) toast(r.message || '设置已导出', 'ok');
    else if (isCanceledResp(r)) toast(r.message || '已取消', 'warn');
    else toast((r && (r.message || r.error)) || '导出设置失败', 'err');
  };
  const is = $('#btnImportSettings');
  if (is) is.onclick = async () => {
    let r = null;
    try { r = await api('import_settings'); } catch (e) { r = { ok: false, message: '导入设置失败：' + e }; }
    if (r && r.ok) {
      if (r.settings) state.settings = r.settings;
      applyTheme();
      applySettingsToUI();
      renderUpdateSection();
      toast(r.message || '设置已导入', 'ok');
    } else if (isCanceledResp(r)) {
      toast(r.message || '已取消', 'warn');
    } else {
      toast((r && (r.message || r.error)) || '导入设置失败', 'err');
    }
  };
  const rs = $('#btnResetSettings');
  if (rs) rs.onclick = async () => {
    const ok = await appConfirm({ title: '恢复默认设置？', message: '外观、下载偏好与代理等设置将恢复默认；登录态与下载目录会保留。', okText: '恢复默认', danger: true });
    if (!ok) return;
    let r = null;
    try { r = await api('reset_settings'); } catch (e) { r = { ok: false, message: '恢复默认设置失败：' + e }; }
    if (r && r.ok) {
      state.settings = r.settings;
      applyTheme();
      applySettingsToUI();
      renderUpdateSection();
      toast('已恢复默认设置', 'ok');
    } else {
      toast((r && (r.message || r.error)) || '恢复默认设置失败，请稍后重试', 'err');
    }
  };
}


/* ============================================================
   Motion & interaction polish: counters, drag&drop,
   speed sparkline, onboarding guide
   ============================================================ */
function parseSpeedText(s) {
  const m = String(s || '').match(/([\d.]+)\s*([KMGT]?i?B)\/s/i);
  if (!m) return 0;
  const v = parseFloat(m[1]) || 0;
  const u = m[2].toUpperCase();
  const mult = { B: 1, KB: 1024, KIB: 1024, MB: 1024 ** 2, MIB: 1024 ** 2, GB: 1024 ** 3, GIB: 1024 ** 3, TB: 1024 ** 4 };
  return v * (mult[u] || 0);
}

function sparkHtml(arr) {
  if (!arr || arr.length < 2) return '';
  const max = Math.max.apply(null, arr.concat([1]));
  const bars = arr.slice(-22).map((v) => `<i data-spark-h="${Math.max(2, Math.round((v / max) * 14))}"></i>`).join('');
  return `<span class="spark" title="最近下载速度趋势">${bars}</span>`;
}

async function updateCoreNow(btn) {
  if (btn && btn.disabled) return null;
  const old = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '更新中…'; }
  let r = null;
  try { r = await api('update_ytdlp'); } catch (e) { r = { ok: false, message: '更新失败：' + e }; }
  if (btn) { btn.disabled = false; btn.textContent = old || '更新核心'; }
  if (r && r.settings) state.settings = r.settings;
  if (r && r.version) { state.boot.ytdlp_version = r.version; state.boot.ytdlp_ok = true; }
  toast((r && r.message) || '更新完成', r && r.ok ? 'ok' : 'err');
  if (welcomeOpen) renderWelcomeEnv();
  return r;
}

let welcomeOpen = false;
let welcomeStep = 0;
const WELCOME_TOTAL = 4;
function renderWelcomeEnv() {
  const box = $('#welcomeEnv');
  if (!box) return;
  const b = state.boot || {};
  const runtimes = Array.isArray(b.runtimes) ? b.runtimes : [];
  const deno = runtimes.find((r) => r && r.name === 'deno');
  const node = runtimes.find((r) => r && r.name === 'node');
  const jsLabel = deno ? 'Deno' : (node ? 'Node' : '');
  const wvVer = String(b.webview2_version || '').trim();
  const bundledTag = (b.frozen || b.portable) ? '<span class="mini-tag ok">已内置</span>' : '<span class="mini-tag ok">已就绪</span>';
  const actBtn = (act, label, title) => `<button type="button" class="link-btn env-act" data-env-act="${act}"${title ? ` title="${esc(title)}"` : ''}>${esc(label)}</button>`;
  const row = (name, tagHtml, plainMeta, actionsHtml) =>
    `<div class="env-row"><span class="env-name">${esc(name)}</span>${tagHtml}${plainMeta ? `<span class="env-ver">${esc(plainMeta)}</span>` : ''}${actionsHtml || ''}</div>`;
  const rows = [];
  if (b.ytdlp_ok) rows.push(row('yt-dlp 下载核心', bundledTag, b.ytdlp_version || '', actBtn('core-update', '检查更新', '先校验官方 SHA-256 再替换核心')));
  else rows.push(row('yt-dlp 下载核心', '<span class="mini-tag warn">未检测到</span>', '解析/下载必需', actBtn('core-dl', '官方下载')));
  if (b.ffmpeg_ok) rows.push(row('FFmpeg / FFprobe', bundledTag, b.ffmpeg_version || '', ''));
  else rows.push(row('FFmpeg / FFprobe', '<span class="mini-tag warn">未检测到</span>', '合并与转码必需', actBtn('ffmpeg-dl', '官方下载')));
  if (jsLabel) rows.push(row('JS 运行时', bundledTag, jsLabel + '（YouTube 等签名挑战）', ''));
  else rows.push(row('JS 运行时', '<span class="mini-tag warn">未检测到</span>', '可选，影响部分海外站', actBtn('deno-dl', 'Deno 官方')));
  if (wvVer && wvVer !== '0.0.0.0') rows.push(row('WebView2 运行时', '<span class="mini-tag ok">系统已安装</span>', wvVer, ''));
  else rows.push(row('WebView2 运行时', '<span class="mini-tag warn">未检测到</span>', '精简版 Win10 可能需安装', actBtn('webview2-dl', '微软官方下载')));

  const allReady = !!(b.ytdlp_ok && b.ffmpeg_ok && jsLabel && wvVer && wvVer !== '0.0.0.0');
  const summary = allReady
    ? '便携运行环境已全部就绪，无需安装 Python、FFmpeg 或 Node.js；按 ? 可随时回来查看本页。'
    : (b.frozen || b.portable)
      ? '下面是检测到的运行组件状态，通常只需处理标为「未检测到」的项目。'
      : '当前为源码运行：需 Python 3.12 及哈希锁定依赖（pip install --require-hashes -r tools/requirements-build.txt）；跑前端测试另需 Node.js（npm ci）。';
  const missingTip = !b.ytdlp_ok ? `<div class="env-note">核心缺失恢复：下载官方 yt-dlp.exe 放入 cli\\ 目录，或用安装包/全量包重新安装覆盖。</div>` : '';
  const detailInner = `<div class="env-summary">${esc(summary)}</div><div class="env-rows">${rows.join('')}</div>${missingTip}` +
    `<div class="env-note">· 浏览器按需即可：只有「从本机浏览器导入 Cookie」才用得到（Edge / Chrome / Firefox 等）；应用内登录窗口不依赖外部浏览器，不必另装。</div>` +
    `<div class="env-note">· 海外平台网络（非安装项）：YouTube / X / TikTok 等需本机网络可访问对应站点，如有代理可在设置中填写。 ${actBtn('proxy', '去设置代理')}</div>`;
  if (allReady) {
    box.innerHTML = `<div class="env-ready"><div class="env-ready-t">✓ 环境已就绪，直接粘贴视频链接就能用</div><div class="env-ready-d">运行所需的 yt-dlp、FFmpeg、Deno 与系统组件全部就绪，不需要安装任何其他软件。</div></div>` +
      `<details class="env-details"><summary>查看组件详情与工具设置（一般不用打开）</summary>${detailInner}</details>`;
  } else {
    box.innerHTML = detailInner;
  }

  $$('#welcomeEnv [data-env-act]').forEach((btn) => {
    btn.onclick = async () => {
      const act = btn.dataset.envAct;
      if (act === 'core-update') { await updateCoreNow(btn); return; }
      const urls = {
        'core-dl': 'https://github.com/yt-dlp/yt-dlp/releases/latest',
        'ffmpeg-dl': 'https://www.gyan.dev/ffmpeg/builds/',
        'deno-dl': 'https://github.com/denoland/deno/releases/latest',
        'webview2-dl': 'https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/',
      };
      if (urls[act]) { try { await api('open_url', urls[act]); } catch (_) { /* ignore */ } return; }
      if (act === 'proxy') {
        closeWelcome(true);
        switchPage('settings');
        setTimeout(() => { const el = $('#setProxy'); if (el) { el.scrollIntoView({ block: 'center' }); try { el.focus(); } catch (_) {} } }, 120);
      }
    };
  });
}
function renderWelcomeStep() {
  const steps = $$('#welcomeSteps .guide-step');
  const total = steps.length || WELCOME_TOTAL;
  steps.forEach((el, i) => {
    el.classList.toggle('current', i === welcomeStep);
    const n = el.querySelector('.guide-n');
    if (n) n.textContent = String(i + 1);
  });
  const dotsBox = $('#welcomeDots');
  if (dotsBox) {
    if (dotsBox.querySelectorAll('i').length !== total) {
      dotsBox.innerHTML = Array.from({ length: total }, () => '<i></i>').join('');
    }
    Array.from(dotsBox.querySelectorAll('i')).forEach((el, i) => el.classList.toggle('on', i === welcomeStep));
  }
  const prev = $('#btnWelcomePrev'); if (prev) prev.classList.toggle('hidden', welcomeStep === 0);
  const next = $('#btnWelcomeNext'); if (next) next.classList.toggle('hidden', welcomeStep >= total - 1);
  const done = $('#btnWelcomeDone'); if (done) done.classList.toggle('hidden', welcomeStep < total - 1);
  if (welcomeStep === 0) renderWelcomeEnv();
}
function openWelcome() {
  const m = $('#welcomeModal');
  welcomeOpen = true;
  welcomeStep = 0;
  if (!m) return;
  renderWelcomeStep();
  pushModal(m);
}
function closeWelcome(done) {
  const m = $('#welcomeModal');
  const wasTop = isModalVisible(m) && getTopModal() === m;
  welcomeOpen = false;
  if (done && wasTop && !state.settings.onboarded) {
    setSetting('onboarded', true, { silent: true });
  }
  popModal(m);
}
function welcomeNext() {
  const total = $$('#welcomeSteps .guide-step').length || WELCOME_TOTAL;
  if (welcomeStep < total - 1) { welcomeStep += 1; renderWelcomeStep(); }
  else closeWelcome(true);
}
function welcomePrev() {
  if (welcomeStep > 0) { welcomeStep -= 1; renderWelcomeStep(); }
}
function bindWelcome() {
  const done = $('#btnWelcomeDone'); if (done) done.onclick = () => closeWelcome(true);
  const cl = $('#btnWelcomeClose'); if (cl) cl.onclick = () => closeWelcome(true);
  const next = $('#btnWelcomeNext'); if (next) next.onclick = () => welcomeNext();
  const prev = $('#btnWelcomePrev'); if (prev) prev.onclick = () => welcomePrev();
  const wm = $('#welcomeModal');
  if (wm) wm.addEventListener('click', (e) => { if (e.target.id === 'welcomeModal') closeWelcome(true); });
  const help = $('#btnHelp'); if (help) help.onclick = () => openWelcome();
}
