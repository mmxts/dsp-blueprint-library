/* DSP 蓝图库 前端（原生 JS，无构建步骤） */
'use strict';

const app = document.getElementById('app');
const topbar = document.getElementById('topbar');
const state = { user: null, localNote: null, newInvite: null, needsSetup: false };
let currentHash = '';

const LOGO = `<svg viewBox="0 0 64 64" aria-hidden="true"><circle cx="32" cy="32" r="10" fill="#4fd6ff"/><ellipse cx="32" cy="32" rx="27" ry="10" fill="none" stroke="#4fd6ff" stroke-width="2.4" transform="rotate(-28 32 32)" opacity=".8"/><ellipse cx="32" cy="32" rx="27" ry="10" fill="none" stroke="#ffc857" stroke-width="2" transform="rotate(38 32 32)" opacity=".75"/><circle cx="53" cy="22" r="2.6" fill="#ffc857"/></svg>`;

// ---------------------------------------------------------------- utilities

function esc(v) {
  return String(v === null || v === undefined ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function num(v) { return Number(v || 0).toLocaleString('zh-CN'); }
function fmtDate(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function fmtBytes(n) {
  n = Number(n || 0);
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1024 / 1024).toFixed(2) + ' MB';
}
function starsStatic(v) {
  const n = Math.max(0, Math.min(5, Math.round(Number(v) || 0)));
  return `<span class="stars-static">${'★'.repeat(n)}<span class="off">${'★'.repeat(5 - n)}</span></span>`;
}

async function api(url, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {}, credentials: 'same-origin' };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  let res;
  try {
    res = await fetch(url, init);
  } catch (e) {
    const err = new Error('连不上服务：' + e.message);
    err.status = 0;
    throw err;
  }
  const ct = res.headers.get('content-type') || '';
  let data;
  if (ct.includes('application/json')) data = await res.json().catch(() => null);
  else data = await res.text();
  if (!res.ok) {
    const err = new Error((data && data.error) || ('出错了（' + res.status + '）'));
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function toast(msg, kind) {
  const wrap = document.getElementById('toast');
  const el = document.createElement('div');
  el.className = 'toast ' + (kind || (kind === 'ok' ? 'ok' : ''));
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; }, 3200);
  setTimeout(() => el.remove(), 3700);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed'; ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (_) {}
    ta.remove();
    return ok;
  }
}

// ---------------------------------------------------------------- chrome/routing

function parseHash() {
  let h = location.hash || '#/';
  if (h.startsWith('#')) h = h.slice(1);
  if (!h.startsWith('/')) h = '/' + h;
  const [p, qs] = h.split('?');
  const parts = p.split('/').filter(Boolean);
  return { name: parts[0] || 'catalog', param: parts[1] || '', params: new URLSearchParams(qs || '') };
}

function renderChrome(active) {
  const u = state.user;
  topbar.innerHTML = `
    <a class="brand" href="#/">${LOGO}
      <span class="brand-text"><b>DSP 蓝图库</b><small>蓝图管理平台</small></span>
    </a>
    <nav class="nav">
      <a href="#/" class="${active === 'catalog' ? 'active' : ''}">蓝图广场</a>
      <a href="#/submit" class="${active === 'submit' ? 'active' : ''}">投稿</a>
      <a href="#/me" class="${active === 'me' ? 'active' : ''}">我的</a>
      ${u && u.role === 'admin' ? `<a href="#/admin" class="${active === 'admin' ? 'active' : ''}">管理</a>` : ''}
    </nav>
    <div class="userbox">
      ${u ? `<span class="who">${esc(u.display_name)}</span><button class="linklike" id="logout-btn">退出</button>`
          : `<a class="btn ghost small" href="#/login">登录 / 注册</a>`}
    </div>`;
  const lb = document.getElementById('logout-btn');
  if (lb) lb.onclick = async () => {
    try { await api('/api/logout', { method: 'POST', body: {} }); } catch (e) {}
    state.user = null;
    toast('已退出');
    location.hash = '#/';
    if (location.hash === '#/') await render();
  };
}

function loginPrompt(msg) {
  app.innerHTML = `<div class="auth-wrap"><div class="panel" style="padding:36px;text-align:center">
    <h2 style="margin-bottom:8px">${esc(msg || '先登录')}</h2>
    <p class="dim">登录以后才能投稿、打分和订阅。</p>
    <a class="btn primary" href="#/login">去登录 / 注册</a>
  </div></div>`;
}

async function render() {
  const r = parseHash();
  const key = location.hash;
  const routeChanged = key !== currentHash;
  currentHash = key;
  if (routeChanged) window.scrollTo(0, 0);
  try {
    if (r.name === 'catalog') await renderCatalog(r.params);
    else if (r.name === 'blueprint') await renderDetail(r.param);
    else if (r.name === 'submit') await renderSubmit();
    else if (r.name === 'me') await renderMe();
    else if (r.name === 'admin') await renderAdmin();
    else if (r.name === 'login') await renderLogin();
    else { location.hash = '#/'; }
  } catch (e) {
    renderChrome('');
    app.innerHTML = `<div class="panel"><h2>出了点问题</h2><div class="box-msg error">${esc(e.message || e)}</div>
      <a class="btn ghost" href="#/">回蓝图广场</a></div>`;
  }
}

// ---------------------------------------------------------------- catalog

function cardHtml(bp) {
  const cover = esc((bp.title || '?').trim().slice(0, 2) || '?');
  const avg = bp.rating_count ? Number(bp.avg_rating).toFixed(1) : '—';
  return `<a class="card" href="#/blueprint/${bp.id}">
    <div class="card-cover">
      <span class="cover-monogram">${cover}</span>
      <span class="chip cover-chip">${esc(bp.category || '未分类')}</span>
      <span class="chip gray cover-ver">v${esc(bp.game_version || '?')}</span>
    </div>
    <div class="card-body">
      <div class="card-title">${esc(bp.title)}</div>
      <div class="card-author">${esc(bp.author_name || '佚名')}</div>
      <p class="card-desc">${esc(bp.description || '作者没写说明。')}</p>
      <div class="card-stats">
        <span>${starsStatic(bp.rating_count ? bp.avg_rating : 0)} <b>${avg}</b>${bp.rating_count ? ` <span class="dim">${bp.rating_count} 人评</span>` : ' <span class="dim">没人评</span>'}</span>
        <span>使用 <b>${bp.use_count}</b></span>
        <span>建筑 <b>${bp.buildings || '—'}</b></span>
      </div>
    </div>
  </a>`;
}

function catalogUrl(v) {
  const p = new URLSearchParams();
  if (v.q) p.set('q', v.q);
  if (v.sort && v.sort !== 'composite') p.set('sort', v.sort);
  if (v.category) p.set('category', v.category);
  if (v.page && v.page > 1) p.set('page', String(v.page));
  const s = p.toString();
  return '#/' + (s ? '?' + s : '');
}

function catalogState(params) {
  return {
    q: params.get('q') || '',
    sort: params.get('sort') || 'composite',
    category: params.get('category') || '',
    page: Math.max(1, parseInt(params.get('page') || '1', 10) || 1),
  };
}

async function renderCatalog(params) {
  renderChrome('catalog');
  const cur = catalogState(params);
  app.innerHTML = `<div class="loading">正在翻蓝图柜…</div>`;
  const qs = new URLSearchParams({ sort: cur.sort, page: String(cur.page), page_size: '24' });
  if (cur.q) qs.set('q', cur.q);
  if (cur.category) qs.set('category', cur.category);
  let data;
  try { data = await api('/api/blueprints?' + qs.toString()); }
  catch (e) { app.innerHTML = `<div class="box-msg error">${esc(e.message)}</div>`; return; }

  const st = data.stats;
  const sortDefs = [
    ['composite', '综合', '口碑 70% + 使用量 30%（临时权重）'],
    ['rating', '评分', '贝叶斯平均：评的人少会往 3 分靠'],
    ['uses', '使用数', '被同步装进游戏的次数'],
    ['new', '最新', '按上传时间'],
  ];
  const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));

  app.innerHTML = `
    <section class="hero">
      <h1>蓝图广场</h1>
      <p>订阅喜欢的蓝图，它就会自动出现在你的游戏蓝图文件夹里。</p>
      <div class="hero-stats">
        <span class="stat"><b>${num(st.blueprints)}</b> 张蓝图</span>
        <span class="stat"><b>${num(st.users)}</b> 位成员</span>
        <span class="stat"><b>${num(st.subscriptions)}</b> 份订阅</span>
        <span class="stat"><b>${num(st.uses)}</b> 次使用</span>
        <span class="stat"><b>${num(st.ratings)}</b> 条评分</span>
      </div>
    </section>

    <div class="toolbar">
      <form class="search" id="search-form">
        <input type="search" id="search-q" placeholder="搜蓝图、作者、标签…" value="${esc(cur.q)}" aria-label="搜索蓝图">
        <button class="btn ghost" type="submit">搜索</button>
      </form>
      <div class="sort-tabs" role="tablist" aria-label="排序">
        ${sortDefs.map(([k, label, tip]) =>
          `<button type="button" data-sort="${k}" title="${esc(tip)}" class="${cur.sort === k ? 'active' : ''}">${label}</button>`).join('')}
      </div>
    </div>

    <div class="chips">
      <button type="button" class="chip-btn ${cur.category === '' ? 'active' : ''}" data-cat="">全部</button>
      ${data.categories.map(c => `<button type="button" class="chip-btn ${cur.category === c.category ? 'active' : ''}" data-cat="${esc(c.category)}">${esc(c.category)} <span class="dim">${c.n}</span></button>`).join('')}
    </div>

    ${data.items.length
      ? `<div class="grid">${data.items.map(cardHtml).join('')}</div>`
      : `<div class="empty"><div style="font-size:17px;margin-bottom:6px">这里还没有蓝图</div><div>${cur.q || cur.category ? '换个关键词或者分类看看。' : '有邀请码的话，登录后点「投稿」发第一张。'}</div></div>`}

    <div class="pager">
      ${cur.page > 1 ? `<a class="btn ghost small" href="${catalogUrl({ ...cur, page: cur.page - 1 })}">← 上一页</a>` : ''}
      <span>第 ${cur.page} / ${totalPages} 页 · 共 ${data.total} 张</span>
      ${cur.page < totalPages ? `<a class="btn ghost small" href="${catalogUrl({ ...cur, page: cur.page + 1 })}">下一页 →</a>` : ''}
    </div>`;

  document.getElementById('search-form').addEventListener('submit', ev => {
    ev.preventDefault();
    const q = document.getElementById('search-q').value.trim();
    location.hash = catalogUrl({ ...cur, q, page: 1 });
  });
  app.querySelectorAll('[data-sort]').forEach(b => {
    b.addEventListener('click', () => { location.hash = catalogUrl({ ...cur, sort: b.dataset.sort, page: 1 }); });
  });
  app.querySelectorAll('[data-cat]').forEach(b => {
    b.addEventListener('click', () => { location.hash = catalogUrl({ ...cur, category: b.dataset.cat, page: 1 }); });
  });
}

// ---------------------------------------------------------------- detail

function detailMetaHtml(bp) {
  const items = [
    ['建筑数', bp.buildings ? num(bp.buildings) + ' 座' : (bp.data_version > 1 ? 'v2 未解析' : '—')],
    ['占地', bp.bounds || '—'],
    ['游戏版本', bp.game_version || '—'],
    ['数据版本', 'v' + bp.data_version],
    ['文件大小', fmtBytes(bp.size_bytes)],
    ['指纹', (bp.fingerprint || '').slice(0, 16) + '…'],
  ];
  return items.map(([k, v]) => `<div class="meta-item"><div class="k">${k}</div><div class="v">${esc(v)}</div></div>`).join('');
}

async function renderDetail(id) {
  renderChrome('');
  app.innerHTML = `<div class="loading">正在打开这张蓝图…</div>`;
  let res;
  try { res = await api('/api/blueprints/' + id); }
  catch (e) { app.innerHTML = `<div class="panel"><div class="box-msg error">${esc(e.message)}</div><a class="btn ghost" href="#/">回蓝图广场</a></div>`; return; }
  const bp = res.blueprint;
  let local = null;
  try { local = await api('/api/local/status'); } catch (e) { local = null; }

  const avg = bp.avg_rating !== null && bp.avg_rating !== undefined ? Number(bp.avg_rating).toFixed(2) : '—';
  const meta = detailMetaHtml(bp);
  const stars = [1, 2, 3, 4, 5].map(i => `<button type="button" class="star-btn ${i <= (bp.my_rating || 0) ? 'on' : ''}" data-star="${i}" title="${i} 星">★</button>`).join('');
  const localHtml = local && local.enabled ? `
      <span class="pathbox">${esc(local.location.blueprint_dir)}</span>
      <div class="action-note">订阅后，运行着的客户端会自动把它放进上面这个目录的 <code>订阅</code> 子文件夹里。</div>
      <div class="btn-row" style="margin-top:10px">
        <button class="btn ghost small" id="detail-sync">立即同步</button>
        <a class="btn ghost small" href="#/me">本机设置</a>
      </div>
      <div class="action-note" id="detail-sync-msg"></div>`
    : `<div class="action-note">本机功能没开（用 <code>--local</code> 启动才有）。</div>`;

  app.innerHTML = `
    <a class="back" href="#/">← 回蓝图广场</a>
    <div class="detail-grid">
      <div>
        <div class="panel">
          <div class="detail-hero">
            <div class="detail-art">${esc((bp.title || '?').trim().slice(0, 2))}</div>
            <div style="min-width:0">
              <span class="chip">${esc(bp.category || '未分类')}</span>
              ${bp.status === 'hidden' ? '<span class="chip red">已下架</span>' : ''}
              <h1>${esc(bp.title)}</h1>
              <div class="byline">作者 <b>${esc(bp.author_name || '佚名')}</b> · 上传于 ${fmtDate(bp.created_at)}${bp.uploader_id && state.user && bp.uploader_id === state.user.id ? ' · 你上传的' : ''}</div>
            </div>
          </div>
          <p class="detail-desc">${esc(bp.description || '作者没写说明。')}</p>
          <div class="meta-grid">${meta}</div>
          <div class="btn-row section-gap">
            <button class="btn ${bp.subscribed ? 'ghost' : 'primary'}" id="subscribe-btn">${bp.subscribed ? '✓ 已订阅（点我取消）' : '订阅这张蓝图'}</button>
            <a class="btn ghost" href="/api/blueprints/${bp.id}/download">下载 .txt</a>
            <button class="btn ghost" id="copy-code-btn">复制蓝图码</button>
            <span class="dim" style="font-size:12px">${esc((bp.tags_list || []).map(t => '#' + t).join(' '))}</span>
          </div>
          ${bp.uploader_id && state.user && bp.uploader_id === state.user.id ? '<div class="action-note">这是你上传的蓝图。</div>' : ''}
        </div>

        <div class="panel section-gap">
          <h2>怎么装进游戏</h2>
          <p class="action-note" style="font-size:13px">点「订阅这张蓝图」。客户端下一轮同步（最多约 20 秒）会下载并写进 <code>Blueprint\订阅\</code>。进游戏，在蓝图界面里找到「订阅」文件夹就能用。取消订阅不会自动删本地文件。</p>
        </div>
      </div>

      <aside class="side-stack">
        <div class="panel">
          <h3>给它打个分</h3>
          <div class="rate-stars" id="rate-stars">${stars}</div>
          <div class="rate-note" id="rate-note">${bp.my_rating ? `你打了 ${bp.my_rating} 星，再点别的星星可以改。` : (state.user ? '点星星就行，一人一票。' : '登录以后才能打分。')}</div>
          <div class="rate-figures">
            <div><b>${avg}</b>平均分</div>
            <div><b>${bp.rating_count}</b>人评过</div>
            <div><b>${Number(bp.bayes_rating || 0).toFixed(2)}</b>贝叶斯分</div>
          </div>
          <div class="rate-note">排序用贝叶斯分：评的人少会往 3 分靠，免得一张五星就冲榜。</div>
        </div>
        <div class="panel">
          <h3>自动装进游戏</h3>
          ${localHtml}
        </div>
      </aside>
    </div>`;

  document.getElementById('subscribe-btn').addEventListener('click', async ev => {
    if (!state.user) { location.hash = '#/login'; return; }
    ev.target.disabled = true;
    try {
      const r = await api(`/api/blueprints/${bp.id}/subscribe`, { method: 'POST', body: {} });
      if (r.blueprint.subscribed) {
        const syncErr = r.sync_error || (r.sync && r.sync.errors && r.sync.errors.length ? '有文件没同步成功' : '');
        toast(syncErr ? '已订阅，但同步出了点问题，去「我的」看看' : '已订阅，蓝图会自动同步到本机', 'ok');
      } else {
        toast('已取消订阅（已经下载到本地的文件不会删）');
      }
      await render();
    } catch (e) { toast(e.message, 'err'); ev.target.disabled = false; }
  });

  document.querySelectorAll('#rate-stars .star-btn').forEach(b => {
    b.addEventListener('click', async () => {
      if (!state.user) { toast('先登录才能打分'); location.hash = '#/login'; return; }
      const stars = Number(b.dataset.star);
      try {
        await api(`/api/blueprints/${bp.id}/rating`, { method: 'POST', body: { stars } });
        toast('给了 ' + stars + ' 星', 'ok');
        await render();
      } catch (e) { toast(e.message, 'err'); }
    });
  });

  const copyBtn = document.getElementById('copy-code-btn');
  if (copyBtn) copyBtn.addEventListener('click', async () => {
    try {
      const text = await api(`/api/blueprints/${bp.id}/download`);
      const ok = await copyText(text);
      toast(ok ? '蓝图码已复制，进游戏 Ctrl+V 就行' : '复制失败了，用「下载 .txt」吧', ok ? 'ok' : 'err');
    } catch (e) { toast(e.message, 'err'); }
  });

  const sy = document.getElementById('detail-sync');
  if (sy) sy.addEventListener('click', async () => {
    const box = document.getElementById('detail-sync-msg');
    if (!state.user) { location.hash = '#/login'; return; }
    sy.disabled = true; box.textContent = '同步中…';
    try {
      const rep = await api('/api/local/sync', { method: 'POST', body: {} });
      box.textContent = `同步完：新装 ${rep.installed.length} 张，已有 ${rep.unchanged} 张，订阅共 ${rep.total} 张。` +
        (rep.errors.length ? ' 有 ' + rep.errors.length + ' 个错误。' : '');
      toast('同步完了', 'ok');
    } catch (e) { box.textContent = e.message; toast(e.message, 'err'); }
    sy.disabled = false;
  });
}

// ---------------------------------------------------------------- submit

async function renderSubmit() {
  renderChrome('submit');
  if (!state.user) { loginPrompt('投稿要先登录'); return; }
  const {categories} = await api('/api/submission-categories');
  if (parseHash().name !== 'submit') return;
  app.innerHTML = `
    <div class="page-head">
      <h1>投稿</h1>
      <p>传一个蓝图 .txt，或者直接把蓝图码贴进来。校验不过的、已经有人传过的会被挡下来。</p>
    </div>
    <form class="panel" id="upload-form">
      <div class="field">
        <label>蓝图文件（.txt）</label>
        <input type="file" id="file" accept=".txt,text/plain">
        <div class="hint">选文件会自动把内容读进下面的框。也可以直接贴蓝图码。</div>
      </div>
      <div class="field">
        <label>蓝图码</label>
        <textarea id="text" rows="7" spellcheck="false" placeholder="BLUEPRINT:..."></textarea>
      </div>
      <div class="grid2">
        <div class="field">
          <label>标题</label>
          <input type="text" id="title" maxlength="100" placeholder="不填就用蓝图里自带的名称">
        </div>
        <div class="field">
          <label for="category">蓝图分类（必选）</label>
          <select id="category" required>
            <option value="">请选择蓝图分类</option>
            ${categories.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('')}
          </select>
          <div class="hint">请严格考虑蓝图分类，任何人都有权对蓝图分类是否错误提出异议（分类错误可能导致蓝图进入裁决庭）。</div>
        </div>
      </div>
      <div class="field">
        <label>标签</label>
        <input type="text" id="tags" maxlength="200" placeholder="用逗号隔开，比如：白糖, 黑盒, 120/min">
      </div>
      <div class="field">
        <label>说明</label>
        <textarea id="description" rows="3" maxlength="4000" placeholder="这是干什么用的、怎么摆、有什么要注意的。"></textarea>
      </div>
      <div class="btn-row">
        <button class="btn primary" type="submit" id="upload-btn">发布蓝图</button>
        <span class="dim" style="font-size:12px">第一个上传这张图的人算作者；管理员可以改。</span>
      </div>
      <div id="upload-msg" class="box-msg" hidden></div>
    </form>`;

  document.getElementById('file').addEventListener('change', async ev => {
    const f = ev.target.files[0];
    if (!f) return;
    try {
      const text = await f.text();
      document.getElementById('text').value = text.trim();
      if (!document.getElementById('title').value) {
        document.getElementById('title').value = f.name.replace(/\.txt$/i, '');
      }
      toast('读进来了：' + f.name, 'ok');
    } catch (e) { toast('文件读不出来：' + e.message, 'err'); }
  });

  document.getElementById('upload-form').addEventListener('submit', async ev => {
    ev.preventDefault();
    const msg = document.getElementById('upload-msg');
    const btn = document.getElementById('upload-btn');
    msg.hidden = true;
    const path = document.getElementById('category').value;
    const body = {
      text: document.getElementById('text').value,
      title: document.getElementById('title').value.trim(),
      category: path.split('/')[0],
      category_path: path,
      tags: document.getElementById('tags').value.trim(),
      description: document.getElementById('description').value.trim(),
    };
    btn.disabled = true; btn.textContent = '校验中…';
    try {
      const res = await api('/api/blueprints', { method: 'POST', body });
      toast('发布成功', 'ok');
      location.hash = '#/blueprint/' + res.blueprint.id;
    } catch (e) {
      msg.hidden = false; msg.className = 'box-msg error';
      msg.innerHTML = esc(e.message) +
        (e.data && e.data.blueprint_id ? ` <a href="#/blueprint/${e.data.blueprint_id}">去看看这张蓝图 →</a>` : '');
      btn.disabled = false; btn.textContent = '发布蓝图';
    }
  });
}

// ---------------------------------------------------------------- me / local

function localPanelHtml(local) {
  if (!local) return `<div class="panel"><h2>本机</h2><div class="action-note">本机功能没开，或者这个服务不是本机模式（启动时加 <code>--local</code>）。</div></div>`;
  const loc = local.location;
  const srcName = { 'path.txt': 'Configs\\path.txt 指定', 'default': '默认文档目录', 'manual': '手动指定' }[loc.source] || loc.source;
  const note = state.localNote;
  const syncItems = local.items || [];
  return `
    <div class="panel" id="local-panel">
      <h2>本机 · 蓝图目录</h2>
      ${note ? `<div class="box-msg ${note.kind || ''}">${note.html}</div>` : ''}
      <div class="status-line">
        <span><span class="dot ${loc.exists ? '' : 'warn'}"></span>${loc.exists ? 'Blueprint 目录存在' : 'Blueprint 目录还没建（同步时会建）'}</span>
        <span class="chip gray">${esc(srcName)}</span>
        ${local.game_running ? '<span class="chip gold">游戏正在运行</span>' : ''}
        ${local.auto_sync ? '<span class="chip green">自动同步 开</span>' : '<span class="chip gray">自动同步 关</span>'}
      </div>
      <span class="pathbox">${esc(loc.blueprint_dir)}</span>
      <div class="kv"><span class="k">游戏目录</span><span class="v">${esc(loc.game_detected || '没找到（可在下面手动填）')}</span></div>
      <div class="kv"><span class="k">path.txt</span><span class="v">${esc(loc.override_raw || '没写（用默认文档目录）')}</span></div>
      <div class="kv"><span class="k">上次同步</span><span class="v">${local.last_sync_at ? fmtTime(local.last_sync_at) : '还没同步过'} · ${syncItems.length} 张</span></div>
      <div class="btn-row" style="margin-top:12px">
        <button class="btn primary small" id="sync-now">立即同步订阅</button>
        <a class="btn ghost small" href="#/" >去蓝图广场</a>
      </div>
      <details class="panel" style="margin-top:16px">
        <summary>手动设置目录</summary>
        <div class="field"><label>游戏目录（自动找不到时填）</label>
          <input type="text" id="set-game" value="${esc(local.game_dir_setting || '')}" placeholder="例如 G:\\SteamLibrary\\steamapps\\common\\Dyson Sphere Program"></div>
        <div class="field"><label>手动指定蓝图目录（一般留空）</label>
          <input type="text" id="set-bp" value="${esc(local.manual_blueprint_dir || '')}" placeholder="例如 H:\\DSP BP\\Dyson Sphere Program\\Blueprint"></div>
        <button class="btn ghost small" id="save-local">保存本机设置</button>
      </details>
      <details class="panel" style="margin-top:14px" id="migrate-panel">
        <summary>迁移蓝图数据目录（改 path.txt）</summary>
        <p class="action-note" style="font-size:12.5px">
          游戏用 <code>Configs\\path.txt</code> 决定整个数据根目录。下面填新位置，程序会把整个 <code>Dyson Sphere Program</code> 目录（Blueprint、Save、Customize 等）复制过去，备份并改写 path.txt。旧的目录留着不删。先关游戏。
        </p>
        <div class="field" style="margin-top:10px"><label>新位置（放 Dyson Sphere Program 这层的地方）</label>
          <input type="text" id="migrate-to" placeholder="例如 E:\\DSPData"></div>
        <button class="btn gold small" id="migrate-btn">开始迁移</button>
        <div id="migrate-result" class="action-note"></div>
      </details>
    </div>`;
}

async function renderMe() {
  renderChrome('me');
  if (!state.user) { loginPrompt('先登录'); return; }
  app.innerHTML = `<div class="loading">打开我的空间…</div>`;
  let subs, ups, local;
  try {
    [subs, ups] = await Promise.all([api('/api/me/subscriptions'), api('/api/me/uploads')]);
  } catch (e) { app.innerHTML = `<div class="box-msg error">${esc(e.message)}</div>`; return; }
  try { local = await api('/api/local/status'); } catch (e) { local = null; }

  const u = state.user;
  app.innerHTML = `
    <div class="page-head">
      <h1>我的</h1>
      <p>${esc(u.display_name)}（@${esc(u.username)}）· ${u.role === 'admin' ? '管理员' : '成员'} · ${fmtDate(u.created_at)} 加入</p>
    </div>
    <div class="me-grid">
      <div>
        <div class="section-title"><h2>我的订阅</h2><span class="count">${subs.items.length} 张</span></div>
        ${subs.items.length ? `<div class="grid">${subs.items.map(cardHtml).join('')}</div>`
          : `<div class="empty">还没订阅。<a href="#/">去蓝图广场逛逛 →</a></div>`}

        <div class="section-title"><h2>我的投稿</h2><span class="count">${ups.items.length} 张</span></div>
        ${ups.items.length ? `<div class="mini-list">${ups.items.map(b => `
          <div class="mini-row">
            <a class="title" href="#/blueprint/${b.id}">${esc(b.title)}</a>
            <span class="sub">${b.status === 'hidden' ? '已下架' : '已发布'} · 评分 ${b.rating_count ? Number(b.avg_rating).toFixed(2) : '—'} · 使用 ${b.use_count}</span>
          </div>`).join('')}</div>`
          : `<div class="empty">还没投过稿。<a href="#/submit">去投稿 →</a></div>`}
      </div>
      <div>${localPanelHtml(local)}</div>
    </div>`;

  if (local) bindLocal(local);
}

function bindLocal(local) {
  const syncBtn = document.getElementById('sync-now');
  if (syncBtn) syncBtn.addEventListener('click', async () => {
    syncBtn.disabled = true;
    try {
      const rep = await api('/api/local/sync', { method: 'POST', body: {} });
      state.localNote = { kind: 'ok', html: `同步完：新装 ${rep.installed.length} 张，已有 ${rep.unchanged} 张，订阅共 ${rep.total} 张。` +
        (rep.errors.length ? ` 有 ${rep.errors.length} 个错误。` : '') + ` 目录：<code>${esc(rep.blueprint_dir)}</code>` };
      toast('同步完了', 'ok');
      await renderMe();
    } catch (e) { toast(e.message, 'err'); syncBtn.disabled = false; }
  });

  const saveBtn = document.getElementById('save-local');
  if (saveBtn) saveBtn.addEventListener('click', async () => {
    try {
      await api('/api/local/settings', { method: 'POST', body: {
        game_dir: document.getElementById('set-game').value.trim(),
        manual_blueprint_dir: document.getElementById('set-bp').value.trim(),
      } });
      state.localNote = { kind: 'ok', html: '本机设置已保存。' };
      toast('保存好了', 'ok');
      await renderMe();
    } catch (e) { toast(e.message, 'err'); }
  });

  const mig = document.getElementById('migrate-btn');
  if (mig) mig.addEventListener('click', async () => {
    const to = document.getElementById('migrate-to').value.trim();
    const out = document.getElementById('migrate-result');
    if (!to) { out.textContent = '先填新位置。'; return; }
    if (!confirm('会把整个 Dyson Sphere Program 数据目录复制到：\n' + to + '\n并改写 path.txt。游戏得先关掉。\n继续？')) return;
    mig.disabled = true; out.textContent = '正在复制，目录大的话要等一会儿…';
    try {
      const rep = await api('/api/local/migrate', { method: 'POST', body: { new_docs_root: to } });
      state.localNote = { kind: 'ok', html: `迁移完成：复制了 ${rep.files} 个文件（${fmtBytes(rep.bytes)}）。<br>新蓝图目录：<code>${esc(rep.new_blueprint_dir)}</code><br>旧目录还留着：<code>${esc(rep.old_blueprint_dir)}</code>` };
      toast('迁移完成', 'ok');
      await renderMe();
    } catch (e) { out.textContent = ''; state.localNote = { kind: 'error', html: '迁移没成：' + esc(e.message) }; toast(e.message, 'err'); await renderMe(); }
  });
}

// ---------------------------------------------------------------- admin

async function renderAdmin() {
  renderChrome('admin');
  if (!state.user) { loginPrompt('管理后台要登录'); return; }
  if (state.user.role !== 'admin') { app.innerHTML = `<div class="panel"><h2>没有权限</h2><p class="dim">只有管理员能进。</p></div>`; return; }
  app.innerHTML = `<div class="loading">读管理数据…</div>`;
  let inv, users, bps;
  try {
    [inv, users, bps] = await Promise.all([
      api('/api/admin/invites'), api('/api/admin/users'),
      api('/api/blueprints?all=1&page_size=100&sort=new'),
    ]);
  } catch (e) { app.innerHTML = `<div class="box-msg error">${esc(e.message)}</div>`; return; }

  app.innerHTML = `
    <div class="page-head"><h1>管理</h1><p>生成邀请码、看用户、给蓝图改作者或上下架。</p></div>
    ${state.newInvite ? `<div class="panel" style="margin-bottom:16px"><h3>新邀请码（只显示这一次）</h3>
      <code style="font-size:20px;padding:8px 12px;display:inline-block">${esc(state.newInvite)}</code>
      <button class="btn ghost small" id="copy-invite">复制</button>
      </div>` : ''}
    <div class="panel">
      <h2>邀请码</h2>
      <form id="invite-form" class="btn-row" style="margin-bottom:12px">
        <input type="text" id="invite-note" placeholder="备注（给谁用）" style="max-width:240px">
        <input type="number" id="invite-days" value="30" min="0" max="3650" title="多少天内有效，0 表示不过期" style="max-width:110px">
        <span class="dim" style="font-size:12px">天有效（0=不过期）</span>
        <button class="btn primary small" type="submit">生成邀请码</button>
      </form>
      <div class="table-wrap"><table class="tbl">
        <tr><th>邀请码</th><th>备注</th><th>状态</th><th>创建</th><th></th></tr>
        ${inv.invites.map(i => `<tr>
          <td><code>${esc(i.code)}</code></td>
          <td>${esc(i.note || '')}</td>
          <td>${i.used_by ? `已用 · ${esc(i.used_by_name || '')}` : (i.expires_at && i.expires_at < Date.now() / 1000 ? '已过期' : '没用')}</td>
          <td class="dim">${fmtDate(i.created_at)}</td>
          <td>${!i.used_by ? `<button class="btn danger small" data-revoke="${esc(i.code)}">删</button>` : ''}</td>
        </tr>`).join('') || '<tr><td colspan="5" class="dim">还没有邀请码。</td></tr>'}
      </table></div>
    </div>

    <div class="panel" style="margin-top:16px">
      <h2>用户（${users.users.length}）</h2>
      <div class="table-wrap"><table class="tbl">
        <tr><th>#</th><th>用户名</th><th>显示名</th><th>角色</th><th>加入</th></tr>
        ${users.users.map(x => `<tr><td>${x.id}</td><td>${esc(x.username)}</td><td>${esc(x.display_name)}</td><td>${x.role === 'admin' ? '管理员' : '成员'}</td><td class="dim">${fmtDate(x.created_at)}</td></tr>`).join('')}
      </table></div>
    </div>

    <div class="panel" style="margin-top:16px">
      <h2>蓝图（含已下架，${bps.total}）</h2>
      <div class="table-wrap"><table class="tbl">
        <tr><th>#</th><th>标题</th><th>作者</th><th>状态</th><th>评分 / 使用</th><th></th></tr>
        ${bps.items.map(b => `<tr>
          <td>${b.id}</td>
          <td><a href="#/blueprint/${b.id}">${esc(b.title)}</a></td>
          <td>${esc(b.author_name)}</td>
          <td>${b.status === 'published' ? '已发布' : (b.status === 'hidden' ? '已下架' : esc(b.status))}</td>
          <td class="dim">${b.rating_count ? Number(b.avg_rating).toFixed(2) : '—'} / ${b.use_count}</td>
          <td>
            <button class="btn ghost small" data-edit-author="${b.id}" data-author="${esc(b.author_name)}">改作者</button>
            <button class="btn ghost small" data-toggle-status="${b.id}" data-status="${b.status}">${b.status === 'published' ? '下架' : '上架'}</button>
          </td>
        </tr>`).join('')}
      </table></div>
    </div>`;

  document.getElementById('invite-form').addEventListener('submit', async ev => {
    ev.preventDefault();
    try {
      const r = await api('/api/admin/invites', { method: 'POST', body: {
        note: document.getElementById('invite-note').value.trim(),
        expires_days: Number(document.getElementById('invite-days').value || 0) || null,
      } });
      state.newInvite = r.code;
      toast('邀请码生成好了', 'ok');
      await renderAdmin();
    } catch (e) { toast(e.message, 'err'); }
  });

  const ci = document.getElementById('copy-invite');
  if (ci) ci.addEventListener('click', async () => {
    const ok = await copyText(state.newInvite || '');
    toast(ok ? '邀请码已复制' : '复制失败', ok ? 'ok' : 'err');
  });

  app.querySelectorAll('[data-revoke]').forEach(btn => btn.addEventListener('click', async () => {
    if (!confirm('删掉这个没用过的邀请码？')) return;
    try { await api('/api/admin/invites/' + encodeURIComponent(btn.dataset.revoke), { method: 'DELETE', body: {} });
      toast('删了', 'ok'); await renderAdmin(); }
    catch (e) { toast(e.message, 'err'); }
  }));

  app.querySelectorAll('[data-edit-author]').forEach(btn => btn.addEventListener('click', async () => {
    const name = prompt('新的作者名', btn.dataset.author || '');
    if (name === null) return;
    try { await api(`/api/admin/blueprints/${btn.dataset.editAuthor}/author`, { method: 'POST', body: { author_name: name.trim() } });
      toast('作者改了', 'ok'); await renderAdmin(); }
    catch (e) { toast(e.message, 'err'); }
  }));

  app.querySelectorAll('[data-toggle-status]').forEach(btn => btn.addEventListener('click', async () => {
    const next = btn.dataset.status === 'published' ? 'hidden' : 'published';
    try { await api(`/api/admin/blueprints/${btn.dataset.toggleStatus}/status`, { method: 'POST', body: { status: next } });
      toast(next === 'hidden' ? '已下架' : '已上架', 'ok'); await renderAdmin(); }
    catch (e) { toast(e.message, 'err'); }
  }));
}

// ---------------------------------------------------------------- login/register

async function renderLogin() {
  renderChrome('');
  if (state.needsSetup) {
    app.innerHTML = `
      <div class="auth-wrap">
        <div class="page-head"><h1>第一次用</h1><p>库里还没有账号。先建一个管理员，以后邀请码都归你发。</p></div>
        <form class="panel auth-card" id="setup-form" style="max-width:480px;margin:0 auto">
          <h2>建管理员账号</h2>
          <div class="sub">这个账号是管理员，能生成邀请码、改作者、上下架蓝图。</div>
          <div class="field"><label>管理员用户名</label><input type="text" id="setup-username" autocomplete="username"></div>
          <div class="field"><label>昵称（最多 8 个字符）</label><input type="text" id="setup-display" placeholder="留空使用登录账号的前 8 个字符"></div>
          <div class="field"><label>密码（至少 6 位）</label><input type="password" id="setup-password" autocomplete="new-password"></div>
          <button class="btn primary" type="submit">建好并进去</button>
          <div class="box-msg error" id="setup-msg" hidden></div>
        </form>
      </div>`;
    document.getElementById('setup-form').addEventListener('submit', async ev => {
      ev.preventDefault();
      const msg = document.getElementById('setup-msg');
      msg.hidden = true;
      try {
        const r = await api('/api/setup', { method: 'POST', body: {
          username: document.getElementById('setup-username').value.trim(),
          display_name: document.getElementById('setup-display').value.trim(),
          password: document.getElementById('setup-password').value,
        } });
        state.user = r.user;
        state.needsSetup = false;
        toast('管理员账号建好了', 'ok');
        location.hash = '#/';
        if (location.hash === '#/') await render();
      } catch (e) { msg.hidden = false; msg.textContent = e.message; }
    });
    return;
  }
  app.innerHTML = `
    <div class="auth-wrap">
      <div class="page-head"><h1>登录 / 注册</h1><p>有号直接登；有邀请码就在右边注册。</p></div>
      <div class="auth-grid">
        <form class="panel auth-card" id="login-form">
          <h2>登录</h2>
          <div class="sub">回到你的订阅和投稿。</div>
          <div class="field"><label>用户名</label><input type="text" id="login-username" autocomplete="username"></div>
          <div class="field"><label>密码</label><input type="password" id="login-password" autocomplete="current-password"></div>
          <button class="btn primary" type="submit">登录</button>
          <div class="box-msg error" id="login-msg" hidden></div>
        </form>
        <form class="panel auth-card" id="register-form">
          <h2>用邀请码注册</h2>
          <div class="sub">邀请码找管理员要。用户名只能用中文、字母、数字、_ 和 -。</div>
          <div class="field"><label>邀请码</label><input type="text" id="reg-invite" placeholder="DSP-XXXX-XXXX" autocomplete="off"></div>
          <div class="field"><label>用户名</label><input type="text" id="reg-username" autocomplete="username"></div>
          <div class="field"><label>昵称（最多 8 个字符）</label><input type="text" id="reg-display" placeholder="留空使用登录账号的前 8 个字符"></div>
          <div class="field"><label>密码（至少 6 位）</label><input type="password" id="reg-password" autocomplete="new-password"></div>
          <button class="btn gold" type="submit">注册</button>
          <div class="box-msg error" id="reg-msg" hidden></div>
        </form>
      </div>
    </div>`;

  document.getElementById('login-form').addEventListener('submit', async ev => {
    ev.preventDefault();
    const msg = document.getElementById('login-msg');
    msg.hidden = true;
    try {
      const r = await api('/api/login', { method: 'POST', body: {
        username: document.getElementById('login-username').value.trim(),
        password: document.getElementById('login-password').value,
      } });
      state.user = r.user;
      state.needsSetup = false;
      toast('欢迎回来，' + r.user.display_name, 'ok');
      location.hash = '#/';
      if (location.hash === '#/') await render();
    } catch (e) { msg.hidden = false; msg.textContent = e.message; }
  });

  document.getElementById('register-form').addEventListener('submit', async ev => {
    ev.preventDefault();
    const msg = document.getElementById('reg-msg');
    msg.hidden = true;
    try {
      const r = await api('/api/register', { method: 'POST', body: {
        invite_code: document.getElementById('reg-invite').value.trim(),
        username: document.getElementById('reg-username').value.trim(),
        display_name: document.getElementById('reg-display').value.trim(),
        password: document.getElementById('reg-password').value,
      } });
      state.user = r.user;
      state.needsSetup = false;
      toast('注册好了，欢迎 ' + r.user.display_name, 'ok');
      location.hash = '#/';
      if (location.hash === '#/') await render();
    } catch (e) { msg.hidden = false; msg.textContent = e.message; }
  });
}

// ---------------------------------------------------------------- boot

(async function boot() {
  try {
    const me = await api('/api/me');
    state.user = me.user || null;
    state.needsSetup = !!me.needs_setup;
  } catch (e) { /* 没登录也能看广场 */ }
  window.addEventListener('hashchange', () => { render(); });
  await render();
})();
