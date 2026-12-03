/* ==========================================================================
   Antigravity RP Studio — Modular Frontend Controller
   ========================================================================== */
(() => {
  'use strict';

  /* ---------- Global State ---------- */
  let rpState = {
    workspace: '',
    workspace_info: null,
    workspaces_root: '',
    active_session_id: null,
    selected_model: '',
    selected_effort: '',
    character_name: '角色',
    user_name: '玩家',
    active_session: null,
    sessions: [],
    status_info: { time: '', location: '' },
    terminal_available: false,
  };
  let availableModels = [];
  let isStreaming = false;
  let streamAbortController = null;
  let quotaState = null;
  let cacheShieldState = null;
  let cacheShieldFetchedAt = 0;

  let compactMode = 'ai';
  let compactKeepTurns = 4;
  let currentPreviewCompactFile = '';
  let isCompacting = false;

  let oocMode = 'attach';
  let oocMessages = [];
  let oocRpConnected = false;
  let isOocStreaming = false;
  let oocAbortController = null;

  let currentDocPath = '';
  let editingSessionId = null;
  let confirmDeleteSessionId = null;
  let confirmDeleteTimer = null;
  let currentPreviewArchive = '';
  let searchTimer = null;
  let toastTimer = null;

  // Card & Persona upload pending files
  let pendingCardFile = null;
  let pendingPersonaAvatarFile = null;
  let browseCurrentPath = '';

  // Wallpaper & Ambient Zoom state
  const AMBIENT_DEFAULTS = { dim: 0.48, posY: 50, blur: 28, feather: 8 };
  let wpState = { active_id: null, dim: 0.48, fit_mode: 'ambient', ambient_pos_y: 50, ambient_blur: 28, ambient_feather: 8, items: [] };
  let pendingWpFile = null;
  let currentScale = 1, tx = 0, ty = 0;
  let isAlt = false, isDrag = false, dsX = 0, dsY = 0, itX = 0, itY = 0;
  let isPinch = false, pinchDist = 0, pinchScale = 1, pinchCX = 0, pinchCY = 0, lastTap = 0;
  let hudHideTimer = null;

  /* ---------- DOM Shortcuts ---------- */
  const $ = (id) => document.getElementById(id);
  const chatScroll = $('chat-scroll');
  const chatList = $('chat-list');
  const rpInput = $('rp-input');
  const btnSend = $('btn-send');
  const toastEl = $('toast');

  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2500);
  }

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function fmtTok(n) {
    const v = Number(n) || 0;
    if (v >= 1000000) return `${(v / 1000000).toFixed(2)}M`;
    if (v >= 1000) return `${(v / 1000).toFixed(1)}k`;
    return String(Math.round(v));
  }

  function fmtDeltaPct(v) {
    const n = Number(v);
    if (Number.isNaN(n) || n <= 0) return '0%';
    if (n < 0.001) return '<0.001%';
    if (n < 0.1) return `-${n.toFixed(3)}%`;
    return `-${n.toFixed(2)}%`;
  }

  function pctLevel(pct) {
    const n = Number(pct);
    if (Number.isNaN(n)) return '';
    if (n >= 45) return 'good';
    if (n >= 20) return 'warn';
    return 'low';
  }

  function hitLevel(hit) {
    const n = Number(hit);
    if (n >= 80) return 'hit-high';
    if (n >= 40) return 'hit-mid';
    return 'hit-low';
  }

  function getCharName() { return (rpState && rpState.character_name) || '角色'; }
  function getUserName() { return (rpState && rpState.user_name) || '玩家'; }

  function getModelDisplayName(mid) {
    if (!mid) return '默认模型';
    const found = availableModels.find((m) => m.id === mid);
    return found ? found.name : mid;
  }

  function formatInline(text) {
    return text
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g, '<em>$1</em>')
      .replace(/(“[^”\n]+”|「[^」\n]+」)/g, '<span class="rp-quote">$1</span>')
      .replace(/\n/g, '<br />');
  }

  function renderRpText(rawText) {
    const safe = escapeHtml(rawText || '').replace(/\r\n/g, '\n');
    return safe.split(/\n{2,}/).map((block) => {
      const t = block.trim();
      if (!t) return '';
      if (/^---+$/.test(t)) return '<hr />';
      if (t.startsWith('&gt;')) return `<blockquote>${formatInline(t.replace(/^&gt;\s?/gm, ''))}</blockquote>`;
      return `<p>${formatInline(t)}</p>`;
    }).join('');
  }

  /* ---------- Theme & Sidebar Responsive Control ---------- */
  function applyTheme(theme) {
    const t = theme === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', t);
    localStorage.setItem('agy_rp_theme', t);
    $('theme-icon-sun').style.display = t === 'dark' ? 'block' : 'none';
    $('theme-icon-moon').style.display = t === 'light' ? 'block' : 'none';
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) metaTheme.setAttribute('content', t === 'light' ? '#f8f9fa' : '#131314');
  }
  applyTheme(localStorage.getItem('agy_rp_theme') || 'dark');

  function isMobileView() { return window.innerWidth < 920; }
  function closeMobileSidebar() { document.body.classList.remove('sidebar-open'); }
  function toggleSidebar() {
    if (isMobileView()) {
      document.body.classList.toggle('sidebar-open');
    } else {
      document.body.classList.toggle('sidebar-collapsed');
    }
  }

  /* ---------- Modals & Popovers ---------- */
  function closeAllPopovers() {
    $('alpha-popover').classList.remove('open');
    $('more-tools-popover').classList.remove('open');
  }
  function openModal(id) {
    closeAllPopovers();
    closeMobileSidebar();
    const el = $(id);
    if (el) {
      el.classList.add('open');
      el.setAttribute('aria-hidden', 'false');
    }
  }
  function closeModal(id) {
    const el = $(id);
    if (el) {
      el.classList.remove('open');
      el.setAttribute('aria-hidden', 'true');
    }
  }
  document.querySelectorAll('.sheet-close').forEach((btn) => {
    btn.addEventListener('click', () => closeModal(btn.getAttribute('data-close')));
  });
  document.querySelectorAll('.sheet-modal').forEach((modal) => {
    modal.addEventListener('click', (e) => { if (e.target === modal) closeModal(modal.id); });
  });

  /* ---------- Opacity Control ---------- */
  function applyCardAlpha(pct) {
    const v = Math.max(10, Math.min(98, Number(pct) || 72));
    document.documentElement.style.setProperty('--card-alpha', (v / 100).toFixed(2));
    $('quick-card-alpha-slider').value = String(v);
    $('quick-card-alpha-val').textContent = `${v}%`;
    $('card-alpha-slider').value = String(v);
    $('card-alpha-val').textContent = `${v}%`;
    localStorage.setItem('agy_card_alpha', String(v));
  }
  function applyChromeAlpha(pct) {
    const v = Math.max(10, Math.min(98, Number(pct) || 78));
    document.documentElement.style.setProperty('--chrome-alpha', (v / 100).toFixed(2));
    $('quick-chrome-alpha-slider').value = String(v);
    $('quick-chrome-alpha-val').textContent = `${v}%`;
    $('chrome-alpha-slider').value = String(v);
    $('chrome-alpha-val').textContent = `${v}%`;
    localStorage.setItem('agy_chrome_alpha', String(v));
  }
  applyCardAlpha(localStorage.getItem('agy_card_alpha') || 72);
  applyChromeAlpha(localStorage.getItem('agy_chrome_alpha') || 78);

  /* ---------- Core Header, Sidebar & Persona Sync ---------- */
  function syncWorkspaceChrome() {
    const ws = rpState.workspace_info || {};
    const cn = getCharName();
    const un = getUserName();
    $('sb-ws-name').textContent = cn || ws.name || '未命名工作区';
    $('sb-ws-path').textContent = rpState.workspace || '-';
    const avBox = $('sb-ws-avatar');
    if (ws.has_avatar && rpState.workspace) {
      avBox.innerHTML = `<img src="/api/rp/workspaces/avatar?path=${encodeURIComponent(rpState.workspace)}&t=${Date.now()}" alt="" />`;
    } else {
      avBox.textContent = (cn || '角').slice(0, 1);
    }

    if ($('input-char-name') && document.activeElement !== $('input-char-name')) $('input-char-name').value = cn;
    if ($('input-user-name') && document.activeElement !== $('input-user-name')) $('input-user-name').value = un;
    rpInput.placeholder = `以「${un}」的身份输入动作或对白… (Ctrl+Enter 发送)`;

    const t = (rpState.status_info && rpState.status_info.time) || '';
    const loc = (rpState.status_info && rpState.status_info.location) || '';
    const parts = [t, loc].filter(Boolean);
    $('top-status-sub').textContent = parts.length ? parts.join(' · ') : (ws.initialized ? '工作区就绪' : '未初始化工作区');

    const termBtn = $('btn-open-terminal');
    if (termBtn) termBtn.style.display = rpState.terminal_available ? 'inline-flex' : 'none';
    $('workspace-path-label').textContent = `工作区：${rpState.workspace || '-'}`;
  }

  function renderSidebarSessions() {
    const box = $('sb-sessions-list');
    box.innerHTML = '';
    (rpState.sessions || []).forEach((s) => {
      const isAct = s.id === rpState.active_session_id;
      const item = document.createElement('div');
      item.className = 'sb-sess-item' + (isAct ? ' active' : '');
      item.innerHTML = `<span class="sb-sess-title">${escapeHtml(s.title || '新对话')}</span><span class="sb-sess-cnt">${s.message_count || 0}</span>`;
      item.addEventListener('click', () => { activateSession(s.id); closeMobileSidebar(); });
      box.appendChild(item);
    });
  }

  function updateModelUI() {
    const mName = getModelDisplayName(rpState.selected_model);
    const eff = rpState.selected_effort ? ` · ${rpState.selected_effort.toUpperCase()}` : '';
    $('top-model-label').textContent = `${mName}${eff}`;
    $('effort-current-label').textContent = rpState.selected_effort ? rpState.selected_effort.toUpperCase() : '跟随模型默认';
    document.querySelectorAll('#effort-group .effort-btn').forEach((b) => {
      b.classList.toggle('active', (b.getAttribute('data-effort') || '') === (rpState.selected_effort || ''));
    });

    const listEl = $('model-list');
    listEl.innerHTML = '';
    const addCard = (id, name) => {
      const act = (rpState.selected_model || '') === id;
      const card = document.createElement('div');
      card.className = 'list-card' + (act ? ' active' : '');
      card.style.cursor = 'pointer';
      card.innerHTML = `<div class="panel-row"><span style="font-weight:600;font-size:13.5px;">${escapeHtml(name)}</span><span style="color:var(--md-primary);font-weight:700;">${act ? '✓' : ''}</span></div>${id ? `<div class="panel-label" style="font-family:ui-monospace,monospace;font-size:11px;">${escapeHtml(id)}</div>` : ''}`;
      card.addEventListener('click', () => saveRpSettings({ selected_model: id }));
      listEl.appendChild(card);
    };
    addCard('', '跟随 CLI 默认模型');
    availableModels.forEach((m) => addCard(m.id, m.name));
    $('model-count-label').textContent = availableModels.length ? `可用模型列表（${availableModels.length} 个）` : '可用模型列表（点右侧刷新）';
  }

  /* ---------- Chat Rendering ---------- */
  function isNearBottom() { return chatScroll.scrollHeight - chatScroll.scrollTop - chatScroll.clientHeight < 140; }
  function scrollToBottom(smooth = false) { chatScroll.scrollTo({ top: chatScroll.scrollHeight, behavior: smooth ? 'smooth' : 'auto' }); }
  function autoGrowInput() {
    rpInput.style.height = 'auto';
    rpInput.style.height = Math.min(150, Math.max(28, rpInput.scrollHeight)) + 'px';
  }
  function updateSendButton() {
    btnSend.textContent = isStreaming ? '停止' : '发送';
    btnSend.classList.toggle('stopping', isStreaming);
  }

  function buildMsgQuotaStrip(msg) {
    const u = msg && msg.usage;
    const q = msg && msg.quota;
    const legacyTok = msg && typeof msg.tokens === 'number' ? msg.tokens : null;
    if (!u && !q && legacyTok === null) return null;
    const strip = document.createElement('div');
    strip.className = 'msg-quota-strip';
    strip.title = '点击打开实时额度监控';
    const chips = [];
    if (u && typeof u === 'object') {
      const isDelta = u.is_turn_delta !== false;
      const net = u.billable_new_tokens ?? ((u.fresh_input_tokens || 0) + (u.output_tokens || 0));
      const tot = u.total_tokens || 0;
      chips.push(`<span class="mq-chip">🪙 ${isDelta ? '净耗' : '累计'} ${fmtTok(net)} / ${fmtTok(tot)}</span>`);
      if ((u.prompt_total_tokens || 0) > 0) {
        const hit = Number(u.cache_hit_rate || 0);
        chips.push(`<span class="mq-chip ${hitLevel(hit)}">⚡ 命中 ${hit.toFixed(1)}%</span>`);
      }
    } else if (legacyTok !== null) {
      chips.push(`<span class="mq-chip">🪙 ${fmtTok(legacyTok)} tok</span>`);
    }
    if (q && typeof q === 'object') {
      const d5 = Number(q.used_5h_pct || 0);
      const dw = Number(q.used_weekly_pct || 0);
      const pool = q.group_key === '3p' ? 'Claude' : 'Gemini';
      chips.push((d5 > 0 || dw > 0)
        ? `<span class="mq-chip quota-used">🔋 ${pool} 5h ${fmtDeltaPct(d5)} · 周 ${fmtDeltaPct(dw)}</span>`
        : `<span class="mq-chip quota-used">🔋 ${pool} 耗极微</span>`);
    }
    if (!chips.length) return null;
    strip.innerHTML = chips.join('');
    strip.addEventListener('click', (e) => { e.stopPropagation(); openQuotaModal(); });
    return strip;
  }

  function createMessageElement(msg, idx, total) {
    if (msg.role === 'system_compact') {
      const wrap = document.createElement('div');
      wrap.className = 'msg-compact-row';
      if (msg.id) wrap.dataset.msgId = msg.id;
      const cm = msg.compact_meta || {};
      const card = document.createElement('div');
      card.className = 'msg-compact-card';
      card.innerHTML = `
        <div class="msg-compact-head">
          <span>🗜 上下文已压缩落盘 · ${escapeHtml(cm.title || '记忆快照')}</span>
          <button type="button" class="mini-op-btn accent" data-open-compact="${escapeHtml(cm.compact_filename || '')}">查看文件</button>
        </div>
        <div style="color:var(--md-text-muted);">${escapeHtml(msg.content || '')}</div>
        <div class="msg-compact-chips">
          <span class="mq-chip">📄 ${escapeHtml(cm.compact_rel_path || '压缩记忆/')}</span>
          <span class="mq-chip hit-high">📉 ${cm.before_tokens ? fmtTok(cm.before_tokens) : '--'} → ${cm.after_tokens ? fmtTok(cm.after_tokens) : '--'} tok ${cm.saved_pct != null ? `省 ${cm.saved_pct}%` : ''}</span>
          ${cm.reset_context ? '<span class="mq-chip quota-used">✨ 已轻装重置，下句无缝续接</span>' : ''}
        </div>
      `;
      card.querySelector('[data-open-compact]')?.addEventListener('click', (e) => {
        openCompactModal(e.currentTarget.getAttribute('data-open-compact') || null);
      });
      wrap.appendChild(card);
      return wrap;
    }

    const row = document.createElement('div');
    row.className = `msg-row ${msg.role}`;
    if (msg.id) row.dataset.msgId = msg.id;

    if (msg.role === 'assistant') {
      const av = document.createElement('div');
      av.className = 'msg-avatar';
      const ws = rpState.workspace_info || {};
      if (ws.has_avatar && rpState.workspace) {
        av.innerHTML = `<img src="/api/rp/workspaces/avatar?path=${encodeURIComponent(rpState.workspace)}" alt="" />`;
      } else {
        av.textContent = getCharName().slice(0, 1);
      }
      row.appendChild(av);
    }

    const card = document.createElement('div');
    card.className = 'msg-card';

    const meta = document.createElement('div');
    meta.className = 'msg-meta';
    const speaker = document.createElement('span');
    speaker.className = 'msg-speaker';
    speaker.textContent = msg.role === 'assistant' ? getCharName() : getUserName();
    meta.appendChild(speaker);

    const sub = document.createElement('span');
    sub.className = 'msg-submeta';
    if (msg.role === 'assistant') {
      const infos = [];
      if (msg.model) infos.push(getModelDisplayName(msg.model));
      if (msg.duration) infos.push(`${msg.duration}s`);
      if (msg.aborted) infos.push('已中止');
      sub.textContent = infos.join(' · ');
    }
    meta.appendChild(sub);
    card.appendChild(meta);

    const contentEl = document.createElement('div');
    contentEl.className = 'msg-content';
    contentEl.innerHTML = renderRpText(msg.content);
    card.appendChild(contentEl);

    if (msg.role === 'assistant' && msg.id) {
      const qStrip = buildMsgQuotaStrip(msg);
      if (qStrip) card.appendChild(qStrip);
    }

    if (msg.id) {
      const footer = document.createElement('div');
      footer.className = 'msg-footer';
      const addAct = (label, fn, cls = '') => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `msg-action-btn ${cls}`;
        b.textContent = label;
        b.addEventListener('click', fn);
        footer.appendChild(b);
      };
      addAct('复制', () => navigator.clipboard?.writeText(msg.content || '').then(() => showToast('已复制')));
      if (msg.role === 'user') {
        addAct('填回输入', () => { rpInput.value = msg.content || ''; autoGrowInput(); rpInput.focus(); });
      }
      if (msg.role === 'assistant' && idx === total - 1 && !isStreaming) {
        addAct('重 Roll', () => regenerateLastReply(msg.id));
      }
      addAct('删除', () => deleteMessage(msg.id), 'danger');
      card.appendChild(footer);
    }

    row.appendChild(card);
    return row;
  }

  function renderWelcomeStage() {
    const ws = rpState.workspace_info || {};
    const uninit = !ws.initialized;
    const stage = document.createElement('div');
    stage.className = 'welcome-stage';
    stage.innerHTML = `
      <div class="welcome-hero">
        <h1>${uninit ? '开始创建你的角色世界' : `你好，${escapeHtml(getUserName())}`}</h1>
        <p>${uninit
          ? `当前目录 <code>${escapeHtml(rpState.workspace || '-')}</code> 还没有角色设定或交接档案。请选择下方任一方式一键初始化：`
          : `当前已载入「${escapeHtml(getCharName())}」工作区，内置实时额度监控、KV-Cache 缓存护盾与本地无损压缩。`}</p>
      </div>
      ${uninit ? '<div class="welcome-alert">💡 提示：空文件夹无需手动写任何 Markdown 文件。导入 SillyTavern 角色卡，或用一句话让 AI 人设向导自动帮你建好 <code>规则.md</code>、<code>设定/</code>、<code>状态.md</code> 与 <code>交接.md</code>。</div>' : ''}
      <div class="welcome-grid">
        <button type="button" class="welcome-card" data-wact="card">
          <div class="welcome-card-icon">📥</div>
          <div class="welcome-card-title">导入酒馆角色卡</div>
          <div class="welcome-card-desc">直接拖入 PNG / JSON / CharX，自动提取世界书与开场白，独立文件夹收纳。</div>
        </button>
        <button type="button" class="welcome-card" data-wact="persona">
          <div class="welcome-card-icon">✨</div>
          <div class="welcome-card-title">AI 向导创建人设</div>
          <div class="welcome-card-desc">用几句话描述角色、世界观和文风，一键生成全套设定档案与开场白。</div>
        </button>
        <button type="button" class="welcome-card" data-wact="${uninit ? 'workspace' : 'resume'}">
          <div class="welcome-card-icon">${uninit ? '📁' : '📖'}</div>
          <div class="welcome-card-title">${uninit ? '切换已有工作区' : '读档续聊'}</div>
          <div class="welcome-card-desc">${uninit ? '浏览本机任意目录或切换到已收纳的角色工作区。' : '自动阅读当前工作区 交接.md 与记忆档案，无缝接续剧情。'}</div>
        </button>
      </div>
    `;
    stage.querySelectorAll('[data-wact]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const a = btn.getAttribute('data-wact');
        if (a === 'card') openCardModal();
        else if (a === 'persona') openPersonaModal();
        else if (a === 'workspace') openWorkspaceModal();
        else if (a === 'resume') triggerResumePrompt();
      });
    });
    chatList.appendChild(stage);
  }

  function renderChat() {
    chatList.innerHTML = '';
    syncWorkspaceChrome();
    const msgs = (rpState.active_session && rpState.active_session.messages) || [];
    if (!msgs.length) {
      renderWelcomeStage();
      return;
    }
    msgs.forEach((m, i) => chatList.appendChild(createMessageElement(m, i, msgs.length)));
    scrollToBottom(false);
  }

  /* ---------- Bootstrap & Settings ---------- */
  async function bootstrapRp() {
    try {
      const res = await fetch('/api/rp/bootstrap');
      if (!res.ok) throw new Error('初始化失败');
      rpState = await res.json();
      renderChat();
      renderSidebarSessions();
      renderSessionsList();
      updateModelUI();
      updateCompactPill();
      loadModels(false);
      loadQuotaStatus(false);
      loadCacheShieldStatus();
    } catch (err) {
      showToast(err.message || '加载失败');
    }
  }

  async function loadModels(force = false) {
    try {
      const res = await fetch('/api/rp/models' + (force ? '?refresh=1' : ''));
      const data = await res.json();
      availableModels = data.models || [];
      updateModelUI();
      if (force) showToast(`已刷新 ${availableModels.length} 个模型`);
    } catch (_) {
      if (force) showToast('获取模型列表失败');
    }
  }

  async function saveRpSettings(patch) {
    if (
      patch && 'selected_model' in patch &&
      cacheShieldState && cacheShieldState.config && cacheShieldState.config.enabled && cacheShieldState.config.model_lock_guard &&
      cacheShieldState.conversation_id && cacheShieldState.locked_model &&
      (patch.selected_model || '') !== cacheShieldState.locked_model &&
      ['hot', 'warm', 'cooling'].includes(cacheShieldState.warmth_level) &&
      (cacheShieldState.last_context_tokens || 0) >= 10000
    ) {
      const ok = window.confirm(
        `⚠️ KV-Cache 防雪崩预警\n\n当前会话已有约 ${fmtTok(cacheShieldState.last_context_tokens)} 热缓存锁定在「${getModelDisplayName(cacheShieldState.locked_model)}」。\n中途切模型会立刻导致热缓存清零！建议先「🗜 压缩上下文」或新建对话再切。\n\n确定强制切换吗？`
      );
      if (!ok) return showToast('🔒 缓存护盾已拦截切模型');
    }
    try {
      const res = await fetch('/api/rp/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || '保存失败');
      rpState.selected_model = data.selected_model || '';
      rpState.selected_effort = data.selected_effort || '';
      if (data.character_name) rpState.character_name = data.character_name;
      if (data.user_name) rpState.user_name = data.user_name;
      syncWorkspaceChrome();
      updateModelUI();
      if ('selected_model' in patch) {
        loadQuotaStatus(false);
        loadCacheShieldStatus();
        showToast(`已切换模型：${getModelDisplayName(rpState.selected_model)}`);
      } else if ('selected_effort' in patch) {
        showToast(`思考深度：${rpState.selected_effort ? rpState.selected_effort.toUpperCase() : '默认'}`);
      } else if ('character_name' in patch || 'user_name' in patch) {
        renderChat();
        showToast(`称呼已更新：${getCharName()} / ${getUserName()}`);
      }
    } catch (err) {
      showToast(err.message || '保存失败');
    }
  }

  /* ---------- Streaming RP Chat ---------- */
  async function sendMessage(rawText, opts = {}) {
    const text = (rawText || '').trim();
    if (!text || isStreaming) return;
    if (!rpState.active_session_id) await bootstrapRp();

    const skipUserAppend = Boolean(opts.skipUserAppend);
    if (!opts.keepInput) { rpInput.value = ''; autoGrowInput(); }

    isStreaming = true;
    updateSendButton();
    streamAbortController = new AbortController();

    const welcomeEl = chatList.querySelector('.welcome-stage');
    if (welcomeEl) welcomeEl.remove();

    if (!skipUserAppend) {
      chatList.appendChild(createMessageElement({ id: null, role: 'user', content: text }, 0, 1));
    }

    const aiRow = document.createElement('div');
    aiRow.className = 'msg-row assistant';
    const ws = rpState.workspace_info || {};
    const avHtml = (ws.has_avatar && rpState.workspace)
      ? `<img src="/api/rp/workspaces/avatar?path=${encodeURIComponent(rpState.workspace)}" alt="" />`
      : escapeHtml(getCharName().slice(0, 1));
    aiRow.innerHTML = `
      <div class="msg-avatar">${avHtml}</div>
      <div class="msg-card">
        <div class="msg-meta"><span class="msg-speaker">${escapeHtml(getCharName())}</span><span class="msg-submeta">回复中…</span></div>
        <div class="msg-status-pill" id="live-status-pill">正在思忖…</div>
        <div class="msg-content" id="live-ai-content"><span class="typing-cursor"></span></div>
      </div>
    `;
    chatList.appendChild(aiRow);
    scrollToBottom(true);

    const liveStatus = aiRow.querySelector('#live-status-pill');
    const liveContent = aiRow.querySelector('#live-ai-content');
    let accText = '';

    try {
      const res = await fetch('/api/rp/chat/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: streamAbortController.signal,
        body: JSON.stringify({
          session_id: rpState.active_session_id,
          message: text,
          model: rpState.selected_model || '',
          effort: rpState.selected_effort || '',
          skip_user_append: skipUserAppend,
        }),
      });
      if (!res.ok) {
        let errMsg = `请求失败 (${res.status})`;
        try { const j = await res.json(); if (j.error) errMsg = j.error; } catch (_) {}
        throw new Error(errMsg);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      const handleBlock = (block) => {
        let evName = 'message';
        const lines = [];
        block.split('\n').forEach((l) => {
          if (l.startsWith('event:')) evName = l.slice(6).trim();
          else if (l.startsWith('data:')) lines.push(l.slice(5).trim());
        });
        if (!lines.length) return;
        let payload = {};
        try { payload = JSON.parse(lines.join('\n')); } catch { return; }

        if (evName === 'status' && payload.text) {
          liveStatus.style.display = 'inline-flex';
          liveStatus.textContent = payload.text;
        } else if (evName === 'delta' && payload.delta) {
          const follow = isNearBottom();
          liveStatus.style.display = 'none';
          accText += payload.delta;
          liveContent.innerHTML = renderRpText(accText) + '<span class="typing-cursor"></span>';
          if (follow) scrollToBottom(false);
        } else if (evName === 'error') {
          showToast(payload.error || '生成出错');
        } else if (evName === 'done') {
          if (payload.status_info) { rpState.status_info = payload.status_info; syncWorkspaceChrome(); }
          liveContent.innerHTML = renderRpText(accText || (payload.message && payload.message.content) || '');
          liveStatus.style.display = 'inline-flex';
          liveStatus.textContent = '📊 正在核算本轮 Token 与反重力额度…';
        } else if (evName === 'quota') {
          liveStatus.style.display = 'none';
          if (payload.summary) applyQuotaSummary(payload.summary, { pulse: true, entry: payload.entry });
          if (payload.shield) applyCacheShieldState(payload.shield);
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split('\n\n');
        buffer = parts.pop() || '';
        parts.forEach(handleBlock);
      }
      if (buffer.trim()) handleBlock(buffer);
    } catch (err) {
      if (err.name !== 'AbortError') showToast(err.message || '连接中断');
    } finally {
      isStreaming = false;
      streamAbortController = null;
      updateSendButton();
      await bootstrapRp();
    }
  }

  async function stopGeneration() {
    if (!isStreaming) return;
    try { await fetch('/api/rp/chat/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: rpState.active_session_id }) }); } catch (_) {}
    if (streamAbortController) streamAbortController.abort();
    showToast('已请求停止');
  }

  async function deleteMessage(mid) {
    if (isStreaming || !rpState.active_session_id) return;
    const res = await fetch(`/api/rp/sessions/${encodeURIComponent(rpState.active_session_id)}/messages/${encodeURIComponent(mid)}`, { method: 'DELETE' });
    if (!res.ok) return showToast('删除失败');
    const data = await res.json();
    rpState.active_session = data.active_session;
    renderChat();
  }

  async function regenerateLastReply(assistantMsgId) {
    if (isStreaming || !rpState.active_session) return;
    const lastUser = [...(rpState.active_session.messages || [])].reverse().find((m) => m.role === 'user');
    if (!lastUser) return;
    await deleteMessage(assistantMsgId);
    sendMessage(lastUser.content, { skipUserAppend: true });
  }

  function triggerResumePrompt() { sendMessage('请先阅读 交接.md 完成读档，然后直接接续上次剧情。', { keepInput: true }); }
  function triggerArchivePrompt() { sendMessage('归档并更新交接', { keepInput: true }); }

  /* ---------- Workspaces Manager & Local Folder Browser ---------- */
  async function loadWorkspaces() {
    try {
      const res = await fetch('/api/rp/workspaces');
      const data = await res.json();
      if (!res.ok) return;
      $('ws-root-label').textContent = `角色默认收纳目录：${data.workspaces_root || '-'}`;
      const grid = $('ws-cards-grid');
      grid.innerHTML = '';
      const items = data.items || [];
      if (!items.length) {
        grid.innerHTML = '<div class="empty-box" style="grid-column:1/-1;">暂无工作区，点击上方导入角色卡或 AI 建人设。</div>';
        return;
      }
      items.forEach((ws) => {
        const card = document.createElement('div');
        card.className = 'ws-card' + (ws.is_active ? ' active' : '');
        const avHtml = ws.has_avatar
          ? `<img src="/api/rp/workspaces/avatar?path=${encodeURIComponent(ws.path)}" alt="" />`
          : escapeHtml((ws.character_name || ws.name || 'W').slice(0, 1));
        const tags = (ws.tags || []).slice(0, 4).map((t) => `<span class="tag-pill">${escapeHtml(t)}</span>`).join('');
        card.innerHTML = `
          <div class="ws-card-top">
            <div class="ws-card-thumb">${avHtml}</div>
            <div style="flex:1;min-width:0;">
              <div class="ws-card-title">${escapeHtml(ws.character_name || ws.name)}</div>
              <div class="ws-card-sub">${escapeHtml(ws.path)}</div>
            </div>
          </div>
          ${ws.tagline ? `<div class="ws-card-tagline">${escapeHtml(ws.tagline)}</div>` : ''}
          <div class="ws-badge-row">
            ${ws.is_active ? '<span class="tag-pill primary">当前使用</span>' : ''}
            ${ws.initialized ? `<span class="tag-pill">${ws.doc_count} 份档案</span>` : '<span class="tag-pill warn">未初始化空目录</span>'}
            ${tags}
          </div>
        `;
        card.addEventListener('click', () => selectWorkspace(ws.path));
        grid.appendChild(card);
      });
    } catch (_) {}
  }

  async function selectWorkspace(pathStr, createIfMissing = false) {
    if (isStreaming) return showToast('请先停止当前生成');
    try {
      const res = await fetch('/api/rp/workspaces/select', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: pathStr, create_if_missing: createIfMissing }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || '切换工作区失败');
      closeModal('workspace-modal');
      await bootstrapRp();
      showToast(`已切换工作区：${data.workspace_info?.character_name || data.workspace_info?.name || pathStr}`);
    } catch (err) {
      showToast(err.message || '切换失败');
    }
  }

  async function browseDirectory(targetPath = '') {
    try {
      const q = targetPath ? `?path=${encodeURIComponent(targetPath)}` : '';
      const res = await fetch(`/api/rp/workspaces/browse${q}`);
      const data = await res.json();
      if (!res.ok) return;
      browseCurrentPath = data.current_path || '';
      $('ws-path-input').value = browseCurrentPath;
      const curInfo = data.current_info || {};
      $('ws-browse-status').textContent = curInfo.initialized ? `✅ 含 ${curInfo.doc_count} 份 RP 档案` : '📂 空目录 / 未初始化（选中后可一键建人设）';

      const drivesBox = $('ws-drives-group');
      drivesBox.innerHTML = '';
      (data.drives || []).forEach((d) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'effort-btn' + (browseCurrentPath.toUpperCase().startsWith(d.toUpperCase()) ? ' active' : '');
        b.textContent = d;
        b.addEventListener('click', () => browseDirectory(d));
        drivesBox.appendChild(b);
      });

      const list = $('ws-dir-list');
      list.innerHTML = '';
      const dirs = data.subdirs || [];
      if (!dirs.length) {
        list.innerHTML = '<div class="empty-box" style="padding:12px;">当前目录下没有子文件夹</div>';
      } else {
        dirs.forEach((d) => {
          const row = document.createElement('div');
          row.className = 'dir-item';
          row.innerHTML = `<span>📁 ${escapeHtml(d.name)}</span>${d.is_rp_workspace ? '<span class="tag-pill primary">RP 工作区</span>' : ''}`;
          row.addEventListener('click', () => browseDirectory(d.path));
          list.appendChild(row);
        });
      }
      $('btn-ws-up').disabled = !data.parent_path;
      $('btn-ws-up').dataset.parent = data.parent_path || '';
    } catch (_) {}
  }

  function openWorkspaceModal(tab = 'cards') {
    openModal('workspace-modal');
    switchWsTab(tab);
  }
  function switchWsTab(tab) {
    document.querySelectorAll('#ws-tabs .seg-tab').forEach((b) => b.classList.toggle('active', b.getAttribute('data-wstab') === tab));
    $('wstab-cards').style.display = tab === 'cards' ? 'flex' : 'none';
    $('wstab-browse').style.display = tab === 'browse' ? 'flex' : 'none';
    if (tab === 'cards') loadWorkspaces();
    else browseDirectory(browseCurrentPath || rpState.workspace || '');
  }

  /* ---------- SillyTavern Card Import ---------- */
  function openCardModal() {
    $('card-import-status').textContent = '';
    $('card-fallback-box').style.display = 'none';
    $('card-user-name').value = getUserName();
    openModal('card-modal');
  }

  function setSelectedCardFile(file) {
    pendingCardFile = file || null;
    $('card-fallback-box').style.display = 'none';
    $('card-import-status').textContent = '';
    const prev = $('card-preview-img');
    if (file) {
      $('card-drop-title').textContent = `已选文件：${file.name} (${(file.size / 1024).toFixed(0)} KB)`;
      if (file.type.startsWith('image/') || file.name.toLowerCase().endsWith('.png')) {
        prev.src = URL.createObjectURL(file);
        prev.style.display = 'block';
        $('card-drop-icon').style.display = 'none';
      } else {
        prev.style.display = 'none';
        $('card-drop-icon').style.display = 'block';
      }
    }
  }

  async function runCardImport() {
    const localPath = ($('card-local-path').value || '').trim();
    if (!pendingCardFile && !localPath) return showToast('请先选择角色卡文件或填写本机路径');

    const btn = $('btn-run-card-import');
    btn.disabled = true;
    btn.textContent = '⏳ 正在解析角色卡并创建独立工作区…';
    $('card-import-status').textContent = '';
    $('card-fallback-box').style.display = 'none';

    try {
      let res;
      if (pendingCardFile) {
        const fd = new FormData();
        fd.append('file', pendingCardFile);
        fd.append('folder_name', ($('card-folder-name').value || '').trim());
        fd.append('user_name', ($('card-user-name').value || '').trim() || getUserName());
        fd.append('set_as_wallpaper', $('card-set-wp-check').checked ? '1' : '0');
        res = await fetch('/api/rp/cards/import', { method: 'POST', body: fd });
      } else {
        res = await fetch('/api/rp/cards/import', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            local_path: localPath,
            folder_name: ($('card-folder-name').value || '').trim(),
            user_name: ($('card-user-name').value || '').trim() || getUserName(),
            set_as_wallpaper: $('card-set-wp-check').checked,
          }),
        });
      }
      const data = await res.json();
      if (!res.ok) {
        if (data.is_image_only) {
          $('card-fallback-msg').textContent = data.error;
          $('card-fallback-box').style.display = 'flex';
          return;
        }
        throw new Error(data.error || '导入失败');
      }
      if (data.wallpaper_state) applyWpState(data.wallpaper_state);
      pendingCardFile = null;
      $('card-local-path').value = '';
      closeModal('card-modal');
      await bootstrapRp();
      const cr = data.card_result || {};
      showToast(`✅ 已导入「${cr.character_name}」${cr.lorebook_count ? `（含 ${cr.lorebook_count} 条世界书）` : ''}`);
    } catch (err) {
      $('card-import-status').textContent = `❌ ${err.message || '导入失败'}`;
    } finally {
      btn.disabled = false;
      btn.textContent = '📥 解析角色卡并创建独立工作区';
    }
  }

  /* ---------- AI Persona Wizard ---------- */
  function openPersonaModal(carryAvatarFile = null) {
    $('persona-status').textContent = '';
    $('persona-user-name').value = getUserName();
    const ws = rpState.workspace_info || {};
    // 若当前工作区已初始化，默认勾选新建子文件夹避免覆盖旧角色；空目录则默认原地初始化
    $('persona-new-folder-check').checked = Boolean(ws.initialized);
    $('persona-folder-name').style.display = $('persona-new-folder-check').checked ? 'block' : 'none';
    if (carryAvatarFile) {
      pendingPersonaAvatarFile = carryAvatarFile;
      $('persona-avatar-label').textContent = `已带入封面图：${carryAvatarFile.name}`;
    } else if (!pendingPersonaAvatarFile) {
      $('persona-avatar-label').textContent = '可选角色封面图：未选择';
    }
    openModal('persona-modal');
  }

  async function runPersonaGenerate(mode = 'ai') {
    const req = ($('persona-req-input').value || '').trim();
    if (mode === 'ai' && !req) return showToast('请先填写你想创建的角色与世界观描述');

    const btnAi = $('btn-run-persona-ai');
    const btnTpl = $('btn-run-persona-tpl');
    btnAi.disabled = true;
    btnTpl.disabled = true;
    $('persona-status').textContent = mode === 'ai' ? '⏳ AI 正在为你编写人设、世界观、规则、交接档案与第一幕开场白（约 10~25 秒）…' : '⏳ 正在初始化通用模板…';

    try {
      const fd = new FormData();
      fd.append('mode', mode);
      fd.append('requirement', req);
      fd.append('character_name', ($('persona-char-name').value || '').trim());
      fd.append('user_name', ($('persona-user-name').value || '').trim() || getUserName());
      fd.append('style_pref', ($('persona-style-pref').value || '').trim());
      fd.append('create_new_folder', $('persona-new-folder-check').checked ? '1' : '0');
      fd.append('folder_name', ($('persona-folder-name').value || '').trim());
      fd.append('set_as_wallpaper', '1');
      if (pendingPersonaAvatarFile) fd.append('avatar', pendingPersonaAvatarFile);

      const res = await fetch('/api/rp/persona/generate', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || '创建失败');
      if (data.wallpaper_state) applyWpState(data.wallpaper_state);
      pendingPersonaAvatarFile = null;
      closeModal('persona-modal');
      await bootstrapRp();
      showToast(`✨ 角色工作区「${data.persona_result?.character_name || '新角色'}」已生成就绪！`);
    } catch (err) {
      $('persona-status').textContent = `❌ ${err.message || '创建失败'}`;
    } finally {
      btnAi.disabled = false;
      btnTpl.disabled = false;
    }
  }

  /* ---------- Quota Monitor Plugin ---------- */
  function applyQuotaSummary(summary, opts = {}) {
    quotaState = summary || null;
    renderQuotaUI(Boolean(opts.pulse));
    if (opts.pulse && opts.entry) {
      const u = opts.entry.usage || {};
      const q = opts.entry.quota;
      const net = fmtTok(u.billable_new_tokens || u.total_tokens || 0);
      const hit = `${Number(u.cache_hit_rate || 0).toFixed(1)}%`;
      const qStr = q && (Number(q.used_5h_pct) > 0 || Number(q.used_weekly_pct) > 0)
        ? ` · 5h ${fmtDeltaPct(q.used_5h_pct)} / 周 ${fmtDeltaPct(q.used_weekly_pct)}` : '';
      showToast(`📊 本轮净耗 ${net} · 命中 ${hit}${qStr}`);
    }
  }

  function renderQuotaUI(pulse = false) {
    if (!quotaState) return;
    const snap = quotaState.snapshot;
    const activeGroup = quotaState.active_group || 'gemini';
    const activeShort = activeGroup === '3p' ? 'Claude/GPT' : 'Gemini';
    const bMap = (snap && snap.buckets) || {};
    const b5h = bMap[activeGroup === '3p' ? '3p-5h' : 'gemini-5h'];
    const bWk = bMap[activeGroup === '3p' ? '3p-weekly' : 'gemini-weekly'];

    const chipQ = $('chip-quota');
    const pillQ = $('pill-quota');
    if (b5h && bWk) {
      const p5 = Number(b5h.remaining_pct);
      const pw = Number(bWk.remaining_pct);
      chipQ.textContent = `📊 5h ${Math.round(p5)}% · 周 ${Math.round(pw)}%`;
      chipQ.className = `hud-chip ${pctLevel(Math.min(p5, pw))}` + (pulse ? ' pulse' : '');
      pillQ.textContent = `📊 5h ${Math.round(p5)}% · 周 ${Math.round(pw)}%`;
    } else {
      chipQ.textContent = '📊 额度';
      pillQ.textContent = '📊 额度监控';
    }

    const poolsBox = $('quota-pools-box');
    if (snap && Array.isArray(snap.groups) && snap.groups.length) {
      const capTime = snap.captured_at ? new Date(snap.captured_at * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '';
      $('quota-updated-label').textContent = `官方额度快照：更新于 ${capTime}`;
      poolsBox.innerHTML = '';
      snap.groups.forEach((g) => {
        const isCur = g.key === activeGroup;
        const card = document.createElement('div');
        card.className = 'list-card' + (isCur ? ' active' : '');
        const rows = (g.buckets || []).map((b) => {
          const pct = Number(b.remaining_pct || 0);
          const title = b.window === '5h' ? '5 小时限额剩余' : '周限额剩余';
          return `
            <div style="display:flex;flex-direction:column;gap:4px;">
              <div class="panel-row"><span style="font-size:12px;">${title}</span><strong style="font-family:ui-monospace,monospace;">${pct.toFixed(2)}%</strong></div>
              <div class="quota-bar-track"><div class="quota-bar-fill ${pctLevel(pct)}" style="width:${Math.max(0, Math.min(100, pct))}%"></div></div>
              <div class="panel-row"><span class="panel-label" style="font-size:11px;">刷新：${escapeHtml(b.reset_in || '--')}</span><span class="panel-label" style="font-size:11px;">${escapeHtml(b.reset_local || '')}</span></div>
            </div>
          `;
        }).join('');
        card.innerHTML = `<div class="panel-row"><strong>${escapeHtml(g.name)}</strong>${isCur ? '<span class="tag-pill primary">当前扣此池</span>' : ''}</div>${rows}`;
        poolsBox.appendChild(card);
      });
    } else {
      $('quota-updated-label').textContent = '暂未获取到官方额度';
      poolsBox.innerHTML = '<div class="empty-box" style="padding:12px;">点击右上刷新获取</div>';
    }

    const ss = quotaState.session_stats || {};
    const all = quotaState.all_stats || {};
    $('qkpi-sess-avg').textContent = ss.turns > 0 ? `${fmtTok(ss.avg_new_tokens)} · ${Number(ss.avg_cache_hit_rate || 0).toFixed(1)}%` : '--';
    $('qkpi-sess-sub').textContent = ss.turns > 0 ? `均轮吞吐 ${fmtTok(ss.avg_total_tokens)} · 缓读 ${fmtTok(ss.cache_read_tokens)}` : '本会话暂无记录';
    $('qkpi-sess-delta').textContent = ss.quota_measured_turns > 0 ? `5h ${fmtDeltaPct(ss.used_5h_pct)}` : '--';
    $('qkpi-sess-turns').textContent = ss.quota_measured_turns > 0 ? `周 ${fmtDeltaPct(ss.used_weekly_pct)}（${ss.quota_measured_turns} 轮实测）` : '发对话后自动实测';
    const est = quotaState.est_weekly_turns_left;
    $('qkpi-est-left').textContent = est != null ? `约 ${est.toLocaleString('zh-CN')} 轮` : '--';
    $('qkpi-est-sub').textContent = est != null ? `按 ${activeShort} 近期均耗推算` : '待产生可计量消耗后估算';
    $('qkpi-all-total').textContent = all.turns > 0 ? `净 ${fmtTok(all.billable_new_tokens)}` : '0 轮';
    $('qkpi-all-sub').textContent = all.turns > 0 ? `${all.turns} 轮 · 均命中 ${Number(all.avg_cache_hit_rate || 0).toFixed(1)}%` : '记录存于本地';

    const listEl = $('quota-log-list');
    listEl.innerHTML = '';
    const entries = quotaState.entries || [];
    if (!entries.length) {
      listEl.innerHTML = '<div class="empty-box" style="padding:14px;">暂无逐轮记录</div>';
      return;
    }
    entries.forEach((it) => {
      const u = it.usage || {};
      const q = it.quota;
      const dStr = it.ts ? new Date(it.ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '';
      const hit = Number(u.cache_hit_rate || 0);
      const think = u.thinking_tokens ? `(思 ${fmtTok(u.thinking_tokens)})` : '';
      const qChip = q ? `<span class="mq-chip quota-used">🔋 5h ${fmtDeltaPct(q.used_5h_pct)} · 周 ${fmtDeltaPct(q.used_weekly_pct)}</span>` : '';
      const card = document.createElement('div');
      card.className = 'list-card';
      card.innerHTML = `
        <div class="panel-row"><strong style="font-size:12px;">${escapeHtml(getModelDisplayName(it.model === 'default' ? '' : it.model))}${it.duration ? ` · ${it.duration}s` : ''}</strong><span class="panel-label" style="font-size:11px;">${dStr}</span></div>
        <div style="font-size:12px;color:var(--md-text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(getUserName())}：${escapeHtml(it.prompt_preview || '')}</div>
        <div style="display:flex;flex-wrap:wrap;gap:5px;font-size:11px;font-family:ui-monospace,monospace;">
          <span class="mq-chip">🪙 净 ${fmtTok(u.billable_new_tokens)} / ${fmtTok(u.total_tokens)}</span>
          <span class="mq-chip ${hitLevel(hit)}">⚡ 命中 ${hit.toFixed(1)}%</span>
          <span class="mq-chip">入 ${fmtTok(u.fresh_input_tokens)} · 缓 ${fmtTok(u.cache_read_tokens)} · 出 ${fmtTok(u.output_tokens)}${think}</span>
          ${qChip}
        </div>
      `;
      listEl.appendChild(card);
    });
  }

  async function loadQuotaStatus(force = false) {
    try {
      const sid = rpState.active_session_id ? `&session_id=${encodeURIComponent(rpState.active_session_id)}` : '';
      const res = await fetch(`/api/rp/quota/status?refresh=${force ? '1' : '0'}${sid}`);
      const data = await res.json();
      if (res.ok) {
        applyQuotaSummary(data, { pulse: false });
        if (force) showToast('已刷新官方实时额度');
      }
    } catch (_) {}
  }

  function openQuotaModal() { openModal('quota-modal'); loadQuotaStatus(false); }

  /* ---------- KV-Cache Shield Plugin ---------- */
  function computeLiveWarmth(st) {
    if (!st || !st.conversation_id || st.idle_sec == null) return { level: 'none', idle: null, rem: 0, label: '未建缓存' };
    const idle = Number(st.idle_sec) + Math.max(0, Math.floor((Date.now() - cacheShieldFetchedAt) / 1000));
    const rem = Math.max(0, 300 - idle);
    if (idle < 180) return { level: 'hot', idle, rem, label: '🔥 热态' };
    if (idle < 260) return { level: 'warm', idle, rem, label: '🌤 微温' };
    if (idle < 300) return { level: 'cooling', idle, rem, label: '⚠️ 临冷' };
    return { level: 'cold', idle, rem, label: '🧊 已冷' };
  }

  function applyCacheShieldState(st) { cacheShieldState = st || null; cacheShieldFetchedAt = Date.now(); renderCacheShieldUI(); }

  function renderCacheShieldUI() {
    const st = cacheShieldState;
    if (!st) return;
    const live = computeLiveWarmth(st);
    const cfg = st.config || {};
    const chipC = $('chip-cache');
    const pillC = $('pill-cache');

    chipC.className = 'hud-chip';
    pillC.classList.remove('warn', 'danger', 'ready');
    if (st.model_mismatch) {
      chipC.classList.add('danger'); chipC.textContent = '🚨 模型不匹配';
      pillC.classList.add('danger'); pillC.textContent = '🚨 切模型预警';
    } else if (live.level === 'hot') {
      chipC.classList.add('good'); chipC.textContent = `🔥 热 ${live.rem}s`;
      pillC.classList.add('ready'); pillC.textContent = `⚡ 护盾 ${st.avg_recent_hit != null ? `${Math.round(st.avg_recent_hit)}%` : '热态'}`;
    } else if (live.level === 'warm') {
      chipC.classList.add('warn'); chipC.textContent = `🌤 温 ${live.rem}s`;
      pillC.classList.add('warn'); pillC.textContent = `⚡ 缓存 ${live.rem}s`;
    } else if (live.level === 'cooling') {
      chipC.classList.add('danger'); chipC.textContent = `⚠️ 临冷 ${live.rem}s`;
      pillC.classList.add('warn'); pillC.textContent = `⚠️ 临冷 ${live.rem}s`;
    } else {
      chipC.textContent = st.conversation_id ? '🧊 已冷' : '⚡ 护盾';
      pillC.textContent = st.over_sweet_spot ? '⚡ 建议压缩' : '⚡ 缓存护盾';
      if (st.over_sweet_spot) pillC.classList.add('warn');
    }

    $('cache-kpi-score').textContent = `${st.health_score ?? '--'} 分`;
    $('cache-kpi-hit').textContent = st.avg_recent_hit != null ? `近 10 轮均命中 ${Number(st.avg_recent_hit).toFixed(1)}%` : '发对话后统计';
    $('cache-kpi-warmth').textContent = live.label;
    $('cache-kpi-ttl').textContent = live.idle != null ? (live.rem > 0 ? `已空闲 ${live.idle}s · 剩 ${live.rem}s` : `已空闲 ${live.idle}s`) : '尚未建立缓存';
    $('cache-kpi-saved').textContent = `${fmtTok(st.total_saved_cache_tokens || 0)} tok`;
    $('cache-kpi-sess-saved').textContent = `本会话省 ${fmtTok(st.sess_saved_cache_tokens || 0)} · 保活 ${st.total_keepalives || 0} 次`;
    const sweet = cfg.sweet_spot_tokens || 45000;
    $('cache-kpi-ctx').textContent = st.last_context_tokens ? `${fmtTok(st.last_context_tokens)} / ${fmtTok(sweet)}` : `-- / ${fmtTok(sweet)}`;
    $('cache-kpi-model').textContent = st.locked_model ? `锁定：${getModelDisplayName(st.locked_model)}` : '未锁定模型';

    $('cache-pure-notool-check').checked = cfg.pure_rp_no_tool !== false;
    $('cache-model-lock-check').checked = cfg.model_lock_guard !== false;
    $('cache-autoka-check').checked = Boolean(cfg.auto_keepalive);
    document.querySelectorAll('#cache-sweetspot-group .effort-btn').forEach((b) => {
      b.classList.toggle('active', Number(b.getAttribute('data-sweet')) === Number(sweet));
    });

    const diagBox = $('cache-diag-list');
    diagBox.innerHTML = '';
    (st.diagnostics || []).forEach((d) => {
      const el = document.createElement('div');
      el.className = `diag-card ${d.level || 'good'}`;
      el.innerHTML = `<strong>${escapeHtml(d.title || '')}</strong><div style="font-size:12px;margin-top:2px;opacity:0.92;">${escapeHtml(d.detail || '')}</div>`;
      diagBox.appendChild(el);
    });
  }

  async function loadCacheShieldStatus() {
    try {
      const sid = rpState.active_session_id ? `?session_id=${encodeURIComponent(rpState.active_session_id)}` : '';
      const res = await fetch(`/api/rp/cache/status${sid}`);
      const data = await res.json();
      if (res.ok) applyCacheShieldState(data);
    } catch (_) {}
  }

  async function updateCacheShieldSettings(patch, tip = '') {
    try {
      const res = await fetch('/api/rp/cache/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || '保存失败');
      applyCacheShieldState(data);
      if (tip) showToast(tip);
    } catch (err) { showToast(err.message || '保存失败'); }
  }

  function openCacheModal() { openModal('cache-modal'); loadCacheShieldStatus(); }

  /* ---------- Context Compactor ---------- */
  function updateCompactPill() {
    const s = rpState.active_session;
    const ready = Boolean(s && s.pending_compact_context && !s.conversation_id);
    $('pill-compact').classList.toggle('ready', ready);
    $('pill-compact').textContent = ready ? '🗜 已轻装待续' : '🗜 压缩上下文';
  }

  async function loadCompactStatus() {
    try {
      const sid = rpState.active_session_id ? `?session_id=${encodeURIComponent(rpState.active_session_id)}` : '';
      const res = await fetch(`/api/rp/compact/list${sid}`);
      const data = await res.json();
      if (!res.ok) return;
      const st = data.stats || {};
      $('compact-cur-msgs').textContent = `${st.message_count || 0} 条 / ${st.turn_count || 0} 轮`;
      $('compact-cur-chars').textContent = `约 ${(st.total_chars || 0).toLocaleString('zh-CN')} 字`;
      $('compact-cur-tok').textContent = `${fmtTok(st.last_context_tokens || st.est_text_tokens || 0)} tok`;
      $('compact-conn-state').textContent = st.last_context_tokens ? '实测上轮吞吐' : (data.has_conversation_id ? '已连线' : '干净会话');

      const banner = $('compact-pending-banner');
      if (data.pending_compact_context && !data.has_conversation_id) {
        banner.style.display = 'block';
        banner.textContent = `✨ 已挂载轻装续接记忆：${data.pending_compact_context.rel_path}，发下一句即无缝接续。`;
      } else {
        banner.style.display = 'none';
      }

      const list = $('compact-file-list');
      list.innerHTML = '';
      const files = data.files || [];
      if (!files.length) {
        list.innerHTML = '<div class="empty-box" style="padding:14px;">工作区 <code>压缩记忆/</code> 暂无压缩档案</div>';
        return;
      }
      files.forEach((f) => {
        const card = document.createElement('div');
        card.className = 'list-card' + (currentPreviewCompactFile === f.filename ? ' active' : '');
        card.innerHTML = `
          <div class="panel-row">
            <strong style="font-size:13px;">${escapeHtml(f.filename)}</strong>
            <div style="display:flex;gap:5px;">
              <button type="button" class="mini-op-btn" data-act="view">查看</button>
              <button type="button" class="mini-op-btn accent" data-act="apply">载入续聊</button>
              <button type="button" class="mini-op-btn danger" data-act="del">删除</button>
            </div>
          </div>
          <div class="panel-label" style="font-size:11px;">${(f.size / 1024).toFixed(1)} KB · <code>${escapeHtml(f.rel_path)}</code></div>
        `;
        card.querySelector('[data-act="view"]').addEventListener('click', () => previewCompactFile(f.filename));
        card.querySelector('[data-act="apply"]').addEventListener('click', () => applyCompactFile(f.filename));
        card.querySelector('[data-act="del"]').addEventListener('click', () => deleteCompactFile(f.filename));
        list.appendChild(card);
      });
    } catch (_) {}
  }

  async function previewCompactFile(fn) {
    if (!fn) return;
    const res = await fetch(`/api/rp/compact/file/${encodeURIComponent(fn)}`);
    const data = await res.json();
    if (!res.ok) return showToast(data.error || '读取失败');
    currentPreviewCompactFile = fn;
    $('compact-preview-title').textContent = data.rel_path;
    $('compact-preview-pre').textContent = data.content || '';
    $('compact-preview-wrap').style.display = 'flex';
    loadCompactStatus();
  }

  async function applyCompactFile(fn) {
    if (isStreaming) return showToast('生成中无法载入');
    const res = await fetch('/api/rp/compact/apply', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: rpState.active_session_id, filename: fn }) });
    const data = await res.json();
    if (!res.ok) return showToast(data.error || '载入失败');
    if (data.active_session) rpState.active_session = data.active_session;
    updateCompactPill();
    loadCompactStatus();
    showToast(`已载入 ${data.rel_path}，下句轻装续接`);
  }

  async function deleteCompactFile(fn) {
    const res = await fetch(`/api/rp/compact/file/${encodeURIComponent(fn)}`, { method: 'DELETE' });
    if (res.ok) {
      if (currentPreviewCompactFile === fn) { currentPreviewCompactFile = ''; $('compact-preview-wrap').style.display = 'none'; }
      loadCompactStatus();
      showToast(`已删除 ${fn}`);
    }
  }

  async function runCompactContext() {
    if (isCompacting || isStreaming) return;
    isCompacting = true;
    const btn = $('btn-run-compact');
    btn.disabled = true;
    btn.textContent = '⏳ 正在压缩并写入本地文件…';
    try {
      const res = await fetch('/api/rp/compact/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: rpState.active_session_id,
          mode: compactMode,
          keep_recent_turns: compactKeepTurns,
          backup_transcript: $('compact-backup-check').checked,
          sync_memory_files: $('compact-sync-check').checked,
          reset_context: $('compact-reset-check').checked,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || '压缩失败');
      if (data.active_session) rpState.active_session = data.active_session;
      if (data.sessions) rpState.sessions = data.sessions;
      renderChat();
      renderSidebarSessions();
      updateCompactPill();
      await loadCompactStatus();
      $('compact-run-status').textContent = `✅ 已写入 ${data.compact_rel_path}（省约 ${data.saved_pct}%）`;
      showToast(`🗜 压缩完成：${data.compact_rel_path}`);
    } catch (err) {
      $('compact-run-status').textContent = `❌ ${err.message || '压缩失败'}`;
    } finally {
      isCompacting = false;
      btn.disabled = false;
      btn.textContent = '🗜 立即压缩并写入本地文件';
    }
  }

  function openCompactModal(fn = null) { $('compact-run-status').textContent = ''; openModal('compact-modal'); loadCompactStatus(); if (fn) previewCompactFile(fn); }

  /* ---------- OOC Director Chat ---------- */
  function updateOocModeUI() {
    document.querySelectorAll('#ooc-mode-tabs .seg-tab').forEach((b) => b.classList.toggle('active', b.getAttribute('data-omode') === oocMode));
    $('ooc-mode-hint').innerHTML = oocMode === 'attach'
      ? (oocRpConnected ? '🔗 直连当前 RP 会话（共享缓存），改文风/节奏后下句立刻生效，不污染主剧情界面。' : '🔗 当前 RP 会话尚未开启对话，将先以独立设定管家沟通并可直接编辑规则文件。')
      : '🧠 独立设定管家：使用干净会话专管改 <code>规则.md</code>、<code>设定/</code>、<code>状态.md</code>，不碰当前 RP 缓存。';
  }

  function renderOocMessages() {
    const box = $('ooc-chat-list');
    box.innerHTML = '';
    if (!oocMessages.length) {
      box.innerHTML = '<div class="empty-box" style="margin:auto;">🎬 与 AI 模型本体的场外导演窗口。<br/>直接提改文风、控字数、禁套话或编辑 <code>规则.md</code>，不会让角色出戏。</div>';
      return;
    }
    oocMessages.forEach((m) => {
      const el = document.createElement('div');
      el.className = `ooc-bubble ${m.role === 'user' ? 'user' : 'assistant'}`;
      el.innerHTML = `
        <div style="font-size:11px;opacity:0.75;margin-bottom:4px;display:flex;justify-content:space-between;">
          <strong>${m.role === 'user' ? '你（导演）' : '模型本体'}</strong>
          <span>${m.mode === 'attach' ? '同会话 OOC' : '独立管家'}${m.duration ? ` · ${m.duration}s` : ''}</span>
        </div>
        <div>${renderRpText(m.content || '')}</div>
        ${m.edited_files ? '<div class="tag-pill primary" style="margin-top:6px;display:inline-block;">📝 已更新工作区规则 / 档案</div>' : ''}
      `;
      box.appendChild(el);
    });
    box.scrollTop = box.scrollHeight;
  }

  async function loadOocHistory() {
    try {
      const sid = rpState.active_session_id ? `?session_id=${encodeURIComponent(rpState.active_session_id)}` : '';
      const res = await fetch(`/api/rp/ooc/history${sid}`);
      const data = await res.json();
      if (!res.ok) return;
      oocMode = data.mode === 'standalone' ? 'standalone' : 'attach';
      oocMessages = data.messages || [];
      oocRpConnected = Boolean(data.rp_has_conversation_id);
      updateOocModeUI();
      renderOocMessages();
    } catch (_) {}
  }

  function openOocModal() { openModal('ooc-modal'); loadOocHistory(); setTimeout(() => $('ooc-input').focus(), 50); }

  async function sendOocMessage() {
    const inp = $('ooc-input');
    const text = (inp.value || '').trim();
    if (!text || isOocStreaming) return;
    inp.value = '';
    isOocStreaming = true;
    const btn = $('btn-ooc-send');
    btn.textContent = '停止';
    oocAbortController = new AbortController();

    const box = $('ooc-chat-list');
    box.querySelector('.empty-box')?.remove();
    const ub = document.createElement('div');
    ub.className = 'ooc-bubble user';
    ub.innerHTML = `<div>${renderRpText(text)}</div>`;
    box.appendChild(ub);

    const ab = document.createElement('div');
    ab.className = 'ooc-bubble assistant';
    ab.innerHTML = '<div style="font-size:11px;opacity:0.75;margin-bottom:4px;" id="ooc-live-s">思考中…</div><div id="ooc-live-c"><span class="typing-cursor"></span></div>';
    box.appendChild(ab);
    box.scrollTop = box.scrollHeight;

    let acc = '';
    let edited = false;
    try {
      const res = await fetch('/api/rp/ooc/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: oocAbortController.signal,
        body: JSON.stringify({ session_id: rpState.active_session_id, message: text, mode: oocMode, model: rpState.selected_model || '', effort: rpState.selected_effort || '' }),
      });
      if (!res.ok) { const j = await res.json().catch(() => ({})); throw new Error(j.error || `请求失败 (${res.status})`); }
      const reader = res.body.getReader();
      const dec = new TextDecoder('utf-8');
      let buf = '';
      const handle = (blk) => {
        let ev = 'message'; const ls = [];
        blk.split('\n').forEach((l) => { if (l.startsWith('event:')) ev = l.slice(6).trim(); else if (l.startsWith('data:')) ls.push(l.slice(5).trim()); });
        if (!ls.length) return;
        let p = {}; try { p = JSON.parse(ls.join('\n')); } catch { return; }
        if (ev === 'status' && p.text) ab.querySelector('#ooc-live-s').textContent = p.text;
        else if (ev === 'delta' && p.delta) { acc += p.delta; ab.querySelector('#ooc-live-c').innerHTML = renderRpText(acc) + '<span class="typing-cursor"></span>'; box.scrollTop = box.scrollHeight; }
        else if (ev === 'error') showToast(p.error || '出错');
        else if (ev === 'done') { if (p.status_info) { rpState.status_info = p.status_info; syncWorkspaceChrome(); } if (p.edited_files) edited = true; }
      };
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const parts = buf.split('\n\n');
        buf = parts.pop() || '';
        parts.forEach(handle);
      }
      if (buf.trim()) handle(buf);
    } catch (err) {
      if (err.name !== 'AbortError') showToast(err.message || '连接中断');
    } finally {
      isOocStreaming = false;
      oocAbortController = null;
      btn.textContent = '发送';
      await loadOocHistory();
      if (edited) showToast('📝 模型已更新工作区规则/档案');
    }
  }

  /* ---------- Sessions, History Search & Archives ---------- */
  function renderSessionsList() {
    const box = $('session-list');
    box.innerHTML = '';
    (rpState.sessions || []).forEach((s) => {
      const act = s.id === rpState.active_session_id;
      const card = document.createElement('div');
      card.className = 'list-card' + (act ? ' active' : '');
      if (editingSessionId === s.id) {
        card.innerHTML = `<div style="display:flex;gap:6px;"><input class="field-input" value="${escapeHtml(s.title)}" maxlength="60" /><button type="button" class="btn-primary" data-a="save" style="flex-shrink:0;">保存</button><button type="button" class="btn-secondary" data-a="cancel" style="flex-shrink:0;">取消</button></div>`;
        const inp = card.querySelector('input');
        card.querySelector('[data-a="save"]').addEventListener('click', () => submitRenameSession(s.id, inp.value));
        card.querySelector('[data-a="cancel"]').addEventListener('click', () => { editingSessionId = null; renderSessionsList(); });
      } else {
        card.innerHTML = `
          <div class="panel-row" style="cursor:pointer;" data-a="open">
            <strong style="font-size:13.5px;">${act ? '● ' : ''}${escapeHtml(s.title)}</strong>
            <span class="panel-label" style="font-size:11px;">${s.message_count || 0} 条</span>
          </div>
          ${s.last_preview ? `<div class="panel-label" style="font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(s.last_preview)}</div>` : ''}
          <div style="display:flex;gap:6px;">
            <button type="button" class="mini-op-btn" data-a="rename">改名</button>
            <button type="button" class="mini-op-btn accent" data-a="export">导出归档</button>
            <button type="button" class="mini-op-btn danger" data-a="del">${confirmDeleteSessionId === s.id ? '确认删除?' : '删除'}</button>
          </div>
        `;
        card.querySelector('[data-a="open"]').addEventListener('click', () => activateSession(s.id));
        card.querySelector('[data-a="rename"]').addEventListener('click', () => { editingSessionId = s.id; renderSessionsList(); });
        card.querySelector('[data-a="export"]').addEventListener('click', () => exportSessionToArchive(s.id));
        card.querySelector('[data-a="del"]').addEventListener('click', () => handleDeleteSession(s.id));
      }
      box.appendChild(card);
    });
  }

  async function createNewSession() {
    if (isStreaming) return showToast('请先等待回复完成');
    const res = await fetch('/api/rp/sessions', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    if (!res.ok) return showToast('新建失败');
    const d = await res.json();
    rpState.active_session_id = d.active_session_id;
    rpState.active_session = d.active_session;
    rpState.sessions = d.sessions;
    renderChat(); renderSidebarSessions(); renderSessionsList(); updateCompactPill(); closeModal('history-modal'); loadQuotaStatus(false); loadCacheShieldStatus();
    showToast('已新建干净会话');
  }

  async function activateSession(sid, jumpMid = null) {
    if (isStreaming) return showToast('请先停止生成');
    const res = await fetch(`/api/rp/sessions/${encodeURIComponent(sid)}/activate`, { method: 'POST' });
    if (!res.ok) return;
    const d = await res.json();
    rpState.active_session_id = d.active_session_id;
    rpState.active_session = d.active_session;
    rpState.sessions = d.sessions;
    renderChat(); renderSidebarSessions(); renderSessionsList(); updateCompactPill(); closeModal('history-modal'); loadQuotaStatus(false); loadCacheShieldStatus();
    if (jumpMid) {
      setTimeout(() => {
        const r = chatList.querySelector(`[data-msg-id="${CSS.escape(jumpMid)}"]`);
        if (r) { r.scrollIntoView({ behavior: 'smooth', block: 'center' }); r.querySelector('.msg-card')?.classList.add('msg-flash'); }
      }, 80);
    }
  }

  async function submitRenameSession(sid, title) {
    const t = (title || '').trim();
    if (!t) return;
    const res = await fetch(`/api/rp/sessions/${encodeURIComponent(sid)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: t }) });
    if (res.ok) { const d = await res.json(); editingSessionId = null; rpState.sessions = d.sessions; if (d.active_session) rpState.active_session = d.active_session; renderSidebarSessions(); renderSessionsList(); }
  }

  async function handleDeleteSession(sid) {
    if (confirmDeleteSessionId !== sid) {
      confirmDeleteSessionId = sid;
      clearTimeout(confirmDeleteTimer);
      confirmDeleteTimer = setTimeout(() => { confirmDeleteSessionId = null; renderSessionsList(); }, 3000);
      renderSessionsList();
      return;
    }
    confirmDeleteSessionId = null;
    const res = await fetch(`/api/rp/sessions/${encodeURIComponent(sid)}`, { method: 'DELETE' });
    if (res.ok) { const d = await res.json(); rpState.active_session_id = d.active_session_id; rpState.active_session = d.active_session; rpState.sessions = d.sessions; renderChat(); renderSidebarSessions(); renderSessionsList(); showToast('已删除会话'); }
  }

  async function exportSessionToArchive(sid) {
    const res = await fetch(`/api/rp/sessions/${encodeURIComponent(sid)}/export`, { method: 'POST' });
    const d = await res.json();
    if (res.ok) { showToast(`已导出 ${d.path}`); loadArchivesList(); }
    else showToast(d.error || '导出失败');
  }

  async function loadArchivesList() {
    const res = await fetch('/api/rp/archives');
    const data = await res.json();
    const list = $('archive-list');
    list.innerHTML = '';
    const arcs = data.archives || [];
    if (!arcs.length) { list.innerHTML = '<div class="empty-box" style="padding:14px;">暂无对话归档</div>'; return; }
    arcs.forEach((a) => {
      const card = document.createElement('div');
      card.className = 'list-card';
      card.innerHTML = `<div class="panel-row"><strong>${escapeHtml(a.filename)}</strong><div style="display:flex;gap:5px;"><button type="button" class="mini-op-btn" data-a="view">预览</button><button type="button" class="mini-op-btn accent" data-a="imp">导入</button><button type="button" class="mini-op-btn danger" data-a="del">删除</button></div></div>`;
      card.querySelector('[data-a="view"]').addEventListener('click', async () => {
        const r = await fetch(`/api/rp/archives/${encodeURIComponent(a.filename)}`);
        const d = await r.json();
        currentPreviewArchive = a.filename;
        $('archive-preview-title').textContent = a.filename;
        $('archive-preview-box').textContent = d.raw || '';
        $('archive-preview-wrap').style.display = 'flex';
      });
      card.querySelector('[data-a="imp"]').addEventListener('click', async () => {
        const r = await fetch('/api/rp/archives/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ filename: a.filename }) });
        if (r.ok) { const d = await r.json(); rpState.active_session_id = d.active_session_id; rpState.active_session = d.active_session; rpState.sessions = d.sessions; renderChat(); renderSidebarSessions(); closeModal('history-modal'); showToast(`已导入 ${a.filename}`); }
      });
      card.querySelector('[data-a="del"]').addEventListener('click', async () => {
        const r = await fetch(`/api/rp/archives/${encodeURIComponent(a.filename)}`, { method: 'DELETE' });
        if (r.ok) { loadArchivesList(); showToast(`已删除 ${a.filename}`); }
      });
      list.appendChild(card);
    });
  }

  /* ---------- Docs Editor ---------- */
  async function openDocsModal() {
    openModal('docs-modal');
    const res = await fetch('/api/rp/docs');
    const data = await res.json();
    const tabs = $('doc-tabs');
    tabs.innerHTML = '';
    const docs = data.docs || [];
    if (!docs.length) {
      $('doc-path-label').textContent = '当前工作区暂无 Markdown 档案（可点 AI 建人设自动生成）';
      $('doc-editor').value = '';
      $('btn-save-doc').disabled = true;
      return;
    }
    docs.forEach((doc) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'effort-btn' + (doc.path === currentDocPath ? ' active' : '');
      b.textContent = doc.path.replace(/\.md$/, '');
      b.addEventListener('click', () => loadDocContent(doc.path));
      tabs.appendChild(b);
    });
    if (!currentDocPath || !docs.some((d) => d.path === currentDocPath)) loadDocContent(docs[0].path);
    else loadDocContent(currentDocPath);
  }

  async function loadDocContent(rel) {
    currentDocPath = rel;
    $('doc-path-label').textContent = rel;
    $('btn-save-doc').disabled = true;
    document.querySelectorAll('#doc-tabs .effort-btn').forEach((b) => b.classList.toggle('active', `${b.textContent}.md` === rel));
    const res = await fetch(`/api/rp/doc?path=${encodeURIComponent(rel)}`);
    const d = await res.json();
    if (res.ok) { $('doc-editor').value = d.content || ''; $('btn-save-doc').disabled = false; }
  }

  /* ---------- Wallpaper Engine ---------- */
  function isAmbientActive() { return Boolean(wpState.active_id && wpState.fit_mode === 'ambient'); }
  function applyAmbientTransform(noTrans = false) {
    const fg = $('bg-fg-wrap');
    fg.style.transition = noTrans ? 'none' : 'transform 0.22s ease';
    fg.style.transform = `translate3d(${tx}px, ${ty}px, 0) scale(${currentScale})`;
  }
  function resetAmbientTransform() { currentScale = 1; tx = 0; ty = 0; applyAmbientTransform(false); $('ambient-zoom-hud').classList.remove('visible'); }

  function applyWpState(st) {
    wpState = { ...wpState, ...st };
    const active = (wpState.items || []).find((i) => i.id === wpState.active_id);
    const bgLayer = $('bg-layer');
    if (active) {
      $('bg-img').src = active.url;
      $('bg-blur').src = active.url;
      bgLayer.classList.add('has-bg');
      bgLayer.setAttribute('data-fit', wpState.fit_mode || 'ambient');
      document.body.classList.add('has-wallpaper');
    } else {
      bgLayer.classList.remove('has-bg');
      document.body.classList.remove('has-wallpaper');
    }
    const dimPct = Math.round((wpState.dim ?? 0.48) * 100);
    document.documentElement.style.setProperty('--bg-dim', String(wpState.dim ?? 0.48));
    document.documentElement.style.setProperty('--ambient-pos-y', `${wpState.ambient_pos_y ?? 50}%`);
    document.documentElement.style.setProperty('--ambient-blur', `${wpState.ambient_blur ?? 28}px`);
    document.documentElement.style.setProperty('--ambient-feather', `${wpState.ambient_feather ?? 8}%`);
    $('wp-dim-slider').value = String(dimPct); $('wp-dim-val').textContent = `${dimPct}%`;
    $('wp-pos-y-slider').value = String(wpState.ambient_pos_y ?? 50); $('wp-pos-y-val').textContent = `${wpState.ambient_pos_y ?? 50}%`;
    $('wp-blur-slider').value = String(wpState.ambient_blur ?? 28); $('wp-blur-val').textContent = `${wpState.ambient_blur ?? 28}px`;
    $('wp-feather-slider').value = String(wpState.ambient_feather ?? 8); $('wp-feather-val').textContent = `${wpState.ambient_feather ?? 8}%`;
    document.querySelectorAll('.wp-mode-btn').forEach((b) => b.classList.toggle('active', b.getAttribute('data-mode') === wpState.fit_mode));
    $('ambient-settings-panel').style.display = wpState.fit_mode === 'ambient' ? 'flex' : 'none';

    const grid = $('wp-grid');
    grid.innerHTML = '';
    if (!(wpState.items || []).length) { grid.innerHTML = '<div class="empty-box" style="grid-column:1/-1;">暂无壁纸，点击上方上传或用角色封面当壁纸</div>'; return; }
    wpState.items.forEach((item) => {
      const act = item.id === wpState.active_id;
      const card = document.createElement('div');
      card.className = 'wp-card' + (act ? ' active' : '');
      card.innerHTML = `
        <div class="wp-thumb-wrap"><img class="wp-thumb" src="${item.url}" alt="" />${act ? '<span class="wp-badge">使用中</span>' : ''}</div>
        <div class="wp-card-body">
          <div style="font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(item.name)}</div>
          <div style="display:flex;gap:5px;"><button type="button" class="mini-op-btn accent" style="flex:1;" data-a="use">应用</button><button type="button" class="mini-op-btn danger" data-a="del">删</button></div>
        </div>
      `;
      card.querySelector('.wp-thumb-wrap').addEventListener('click', () => updateWpSettings({ active_id: item.id }));
      card.querySelector('[data-a="use"]').addEventListener('click', () => updateWpSettings({ active_id: item.id }));
      card.querySelector('[data-a="del"]').addEventListener('click', async () => {
        const r = await fetch(`/api/wallpapers/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
        if (r.ok) applyWpState(await r.json());
      });
      grid.appendChild(card);
    });
  }

  async function fetchWallpapers() {
    try { const r = await fetch('/api/wallpapers'); if (r.ok) applyWpState(await r.json()); } catch (_) {}
  }
  async function updateWpSettings(patch) {
    const r = await fetch('/api/wallpaper/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) });
    if (r.ok) applyWpState(await r.json());
  }

  /* ---------- Event Bindings ---------- */
  $('btn-toggle-sidebar').addEventListener('click', toggleSidebar);
  $('btn-close-sidebar').addEventListener('click', () => { if (isMobileView()) closeMobileSidebar(); else document.body.classList.add('sidebar-collapsed'); });
  $('sidebar-backdrop').addEventListener('click', closeMobileSidebar);
  $('btn-toggle-theme').addEventListener('click', () => applyTheme(document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light'));

  // Sidebar & Top Bar Actions
  $('sb-ws-card').addEventListener('click', () => openWorkspaceModal('cards'));
  $('btn-sb-new-chat').addEventListener('click', createNewSession);
  $('btn-sb-import-card').addEventListener('click', openCardModal);
  $('btn-sb-persona').addEventListener('click', () => openPersonaModal(null));
  $('btn-sb-workspaces').addEventListener('click', () => openWorkspaceModal('cards'));
  $('btn-sb-ooc').addEventListener('click', openOocModal);
  $('btn-open-history').addEventListener('click', () => { renderSessionsList(); openModal('history-modal'); });
  $('btn-open-docs').addEventListener('click', openDocsModal);
  $('btn-open-wp').addEventListener('click', () => { fetchWallpapers(); openModal('wp-modal'); });
  $('btn-open-model').addEventListener('click', () => { updateModelUI(); openModal('model-modal'); if (!availableModels.length) loadModels(false); });
  $('chip-cache').addEventListener('click', openCacheModal);
  $('chip-quota').addEventListener('click', openQuotaModal);

  // Composer Toolbar & Popovers
  $('pill-ooc').addEventListener('click', openOocModal);
  $('pill-compact').addEventListener('click', () => openCompactModal(null));
  $('pill-cache').addEventListener('click', openCacheModal);
  $('pill-quota').addEventListener('click', openQuotaModal);
  $('pill-alpha').addEventListener('click', () => { $('more-tools-popover').classList.remove('open'); $('alpha-popover').classList.toggle('open'); });
  $('btn-close-alpha-pop').addEventListener('click', () => $('alpha-popover').classList.remove('open'));
  $('pill-pure').addEventListener('click', () => { closeAllPopovers(); document.body.classList.add('pure-view'); showToast('已进入赏图模式'); });
  $('pure-exit-btn').addEventListener('click', () => document.body.classList.remove('pure-view'));
  $('pill-resume').addEventListener('click', triggerResumePrompt);
  $('pill-archive').addEventListener('click', triggerArchivePrompt);
  $('pill-remember').addEventListener('click', () => { if (!rpInput.value.startsWith('记住：')) rpInput.value = '记住：' + rpInput.value; autoGrowInput(); rpInput.focus(); });
  $('pill-quotes').addEventListener('click', () => {
    const s = rpInput.selectionStart ?? rpInput.value.length, e = rpInput.selectionEnd ?? rpInput.value.length;
    rpInput.value = rpInput.value.slice(0, s) + `“${rpInput.value.slice(s, e)}”` + rpInput.value.slice(e);
    rpInput.setSelectionRange(s + 1 + (e - s), s + 1 + (e - s)); autoGrowInput(); rpInput.focus();
  });

  $('btn-more-tools').addEventListener('click', () => { $('alpha-popover').classList.remove('open'); $('more-tools-popover').classList.toggle('open'); });
  $('btn-close-more-pop').addEventListener('click', () => $('more-tools-popover').classList.remove('open'));
  document.querySelectorAll('#more-tools-popover [data-act]').forEach((b) => {
    b.addEventListener('click', () => {
      const a = b.getAttribute('data-act');
      $('more-tools-popover').classList.remove('open');
      if (a === 'cache') openCacheModal();
      else if (a === 'card') openCardModal();
      else if (a === 'persona') openPersonaModal(null);
      else if (a === 'workspace') openWorkspaceModal('cards');
      else if (a === 'alpha') $('alpha-popover').classList.add('open');
      else if (a === 'pure') { document.body.classList.add('pure-view'); showToast('已进入赏图模式'); }
      else if (a === 'resume') triggerResumePrompt();
      else if (a === 'archive') triggerArchivePrompt();
      else if (a === 'remember') $('pill-remember').click();
      else if (a === 'quotes') $('pill-quotes').click();
      else if (a === 'docs') openDocsModal();
      else if (a === 'wp') { fetchWallpapers(); openModal('wp-modal'); }
    });
  });

  // Alpha sliders
  $('quick-card-alpha-slider').addEventListener('input', (e) => applyCardAlpha(e.target.value));
  $('card-alpha-slider').addEventListener('input', (e) => applyCardAlpha(e.target.value));
  $('quick-chrome-alpha-slider').addEventListener('input', (e) => applyChromeAlpha(e.target.value));
  $('chrome-alpha-slider').addEventListener('input', (e) => applyChromeAlpha(e.target.value));
  document.querySelectorAll('#alpha-preset-group button').forEach((b) => {
    b.addEventListener('click', () => { applyCardAlpha(b.getAttribute('data-card')); applyChromeAlpha(b.getAttribute('data-chrome')); });
  });

  // Composer Input
  rpInput.addEventListener('input', autoGrowInput);
  rpInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) { e.preventDefault(); sendMessage(rpInput.value); }
  });
  btnSend.addEventListener('click', () => { if (isStreaming) stopGeneration(); else sendMessage(rpInput.value); });

  // Workspace Modal
  document.querySelectorAll('#ws-tabs .seg-tab').forEach((b) => b.addEventListener('click', () => switchWsTab(b.getAttribute('data-wstab'))));
  $('btn-ws-open-card').addEventListener('click', () => { closeModal('workspace-modal'); openCardModal(); });
  $('btn-ws-open-persona').addEventListener('click', () => { closeModal('workspace-modal'); openPersonaModal(null); });
  $('btn-ws-go-path').addEventListener('click', () => browseDirectory($('ws-path-input').value.trim()));
  $('btn-ws-up').addEventListener('click', () => { const p = $('btn-ws-up').dataset.parent; if (p) browseDirectory(p); });
  $('btn-ws-select-current').addEventListener('click', () => selectWorkspace($('ws-path-input').value.trim() || browseCurrentPath, true));
  $('btn-ws-create-folder').addEventListener('click', async () => {
    const fn = ($('ws-new-folder-name').value || '').trim();
    if (!fn) return showToast('请输入新文件夹名');
    const res = await fetch('/api/rp/workspaces/create', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ folder_name: fn, parent_dir: browseCurrentPath }) });
    const d = await res.json();
    if (!res.ok) return showToast(d.error || '创建失败');
    $('ws-new-folder-name').value = '';
    closeModal('workspace-modal');
    await bootstrapRp();
    showToast(`已新建并切换到空白工作区「${fn}」`);
  });

  // Card Import Modal
  const dropzone = $('card-dropzone');
  dropzone.addEventListener('click', () => $('card-file-input').click());
  $('card-file-input').addEventListener('change', (e) => { if (e.target.files?.[0]) setSelectedCardFile(e.target.files[0]); });
  dropzone.addEventListener('dragover', (e) => { e.preventDefault(); dropzone.classList.add('dragover'); });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragover'));
  dropzone.addEventListener('drop', (e) => { e.preventDefault(); dropzone.classList.remove('dragover'); if (e.dataTransfer?.files?.[0]) setSelectedCardFile(e.dataTransfer.files[0]); });
  $('btn-run-card-import').addEventListener('click', runCardImport);
  $('btn-card-to-persona').addEventListener('click', () => { const f = pendingCardFile; closeModal('card-modal'); openPersonaModal(f); });

  // Persona Wizard Modal
  document.querySelectorAll('#persona-presets .effort-btn').forEach((b) => {
    b.addEventListener('click', () => { $('persona-req-input').value = b.getAttribute('data-req') || ''; });
  });
  $('persona-new-folder-check').addEventListener('change', (e) => { $('persona-folder-name').style.display = e.target.checked ? 'block' : 'none'; });
  $('btn-pick-persona-avatar').addEventListener('click', () => $('persona-avatar-input').click());
  $('persona-avatar-input').addEventListener('change', (e) => {
    const f = e.target.files?.[0];
    if (f) { pendingPersonaAvatarFile = f; $('persona-avatar-label').textContent = `已选封面图：${f.name}`; }
  });
  $('btn-run-persona-ai').addEventListener('click', () => runPersonaGenerate('ai'));
  $('btn-run-persona-tpl').addEventListener('click', () => runPersonaGenerate('template'));

  // Model & Persona Name Modal
  $('btn-save-names').addEventListener('click', () => {
    const cn = ($('input-char-name').value || '').trim();
    const un = ($('input-user-name').value || '').trim();
    if (!cn || !un) return showToast('称呼不能为空');
    saveRpSettings({ character_name: cn, user_name: un });
  });
  $('btn-refresh-models').addEventListener('click', () => loadModels(true));
  document.querySelectorAll('#effort-group .effort-btn').forEach((b) => b.addEventListener('click', () => saveRpSettings({ selected_effort: b.getAttribute('data-effort') || '' })));

  // OOC Modal
  document.querySelectorAll('#ooc-mode-tabs .seg-tab').forEach((b) => b.addEventListener('click', () => { oocMode = b.getAttribute('data-omode') || 'attach'; updateOocModeUI(); }));
  document.querySelectorAll('#ooc-presets .effort-btn').forEach((b) => b.addEventListener('click', () => { $('ooc-input').value = b.getAttribute('data-prompt') || ''; $('ooc-input').focus(); }));
  $('btn-ooc-send').addEventListener('click', () => { if (isOocStreaming) { fetch('/api/rp/ooc/stop', { method: 'POST' }); oocAbortController?.abort(); } else sendOocMessage(); });
  $('ooc-input').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) { e.preventDefault(); sendOocMessage(); } });
  $('btn-ooc-clear').addEventListener('click', async () => { if (!isOocStreaming && (await fetch('/api/rp/ooc/clear', { method: 'POST' })).ok) { oocMessages = []; renderOocMessages(); showToast('已清空导演对话'); } });

  // Quota Modal
  $('btn-refresh-quota').addEventListener('click', () => loadQuotaStatus(true));
  $('btn-clear-quota-log').addEventListener('click', async () => { const r = await fetch('/api/rp/quota/clear', { method: 'POST' }); if (r.ok) { applyQuotaSummary(await r.json()); showToast('已清空监控日志'); } });
  $('quota-badge-toggle').checked = localStorage.getItem('rp_quota_badge_v1') !== '0';
  document.body.classList.toggle('hide-quota-badges', !$('quota-badge-toggle').checked);
  $('quota-badge-toggle').addEventListener('change', (e) => { localStorage.setItem('rp_quota_badge_v1', e.target.checked ? '1' : '0'); document.body.classList.toggle('hide-quota-badges', !e.target.checked); });

  // Cache Shield Modal
  $('cache-pure-notool-check').addEventListener('change', (e) => updateCacheShieldSettings({ pure_rp_no_tool: e.target.checked }, e.target.checked ? '🔇 已开启静默纯聊护盾' : '已关闭静默纯聊护盾'));
  $('cache-model-lock-check').addEventListener('change', (e) => updateCacheShieldSettings({ model_lock_guard: e.target.checked }, e.target.checked ? '🔒 已开启模型防误切护盾' : '已关闭模型防误切'));
  $('cache-autoka-check').addEventListener('change', (e) => updateCacheShieldSettings({ auto_keepalive: e.target.checked }, e.target.checked ? '🔥 已开启后台自动保活' : '已关闭后台自动保活'));
  document.querySelectorAll('#cache-sweetspot-group .effort-btn').forEach((b) => b.addEventListener('click', () => updateCacheShieldSettings({ sweet_spot_tokens: Number(b.getAttribute('data-sweet')) }, `甜蜜区阈值已设为 ${fmtTok(b.getAttribute('data-sweet'))}`)));
  $('btn-cache-keepalive').addEventListener('click', async () => {
    const btn = $('btn-cache-keepalive');
    btn.disabled = true; btn.textContent = '⏳ 保活中…';
    try {
      const r = await fetch('/api/rp/cache/keepalive', { method: 'POST' });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || '保活失败');
      applyCacheShieldState(d);
      showToast(`🔥 缓存保活成功（${d.ping?.elapsed || '--'}s）`);
    } catch (err) { showToast(err.message || '保活失败'); }
    finally { btn.disabled = false; btn.textContent = '🔥 立即保活'; }
  });
  $('btn-cache-goto-compact').addEventListener('click', () => { closeModal('cache-modal'); openCompactModal(null); });

  // Compact Modal
  document.querySelectorAll('#compact-mode-tabs .seg-tab').forEach((b) => b.addEventListener('click', () => { compactMode = b.getAttribute('data-cmode') || 'ai'; document.querySelectorAll('#compact-mode-tabs .seg-tab').forEach((x) => x.classList.toggle('active', x === b)); }));
  document.querySelectorAll('#compact-keep-group .effort-btn').forEach((b) => b.addEventListener('click', () => { compactKeepTurns = Number(b.getAttribute('data-keep')) || 4; document.querySelectorAll('#compact-keep-group .effort-btn').forEach((x) => x.classList.toggle('active', x === b)); }));
  $('btn-run-compact').addEventListener('click', runCompactContext);
  $('btn-refresh-compact-files').addEventListener('click', loadCompactStatus);
  $('btn-close-compact-preview').addEventListener('click', () => { currentPreviewCompactFile = ''; $('compact-preview-wrap').style.display = 'none'; loadCompactStatus(); });
  $('btn-apply-preview-compact').addEventListener('click', () => { if (currentPreviewCompactFile) applyCompactFile(currentPreviewCompactFile); });

  // History & Docs & Wallpapers
  document.querySelectorAll('#history-tabs .seg-tab').forEach((b) => b.addEventListener('click', () => {
    const t = b.getAttribute('data-htab');
    document.querySelectorAll('#history-tabs .seg-tab').forEach((x) => x.classList.toggle('active', x === b));
    $('htab-sessions').style.display = t === 'sessions' ? 'flex' : 'none';
    $('htab-archives').style.display = t === 'archives' ? 'flex' : 'none';
    if (t === 'archives') loadArchivesList();
  }));
  $('btn-new-session').addEventListener('click', createNewSession);
  $('btn-clear-current-session').addEventListener('click', async () => {
    if (isStreaming || !rpState.active_session_id) return;
    const r = await fetch(`/api/rp/sessions/${encodeURIComponent(rpState.active_session_id)}/clear`, { method: 'POST' });
    if (r.ok) { const d = await r.json(); rpState.active_session = d.active_session; rpState.sessions = d.sessions; renderChat(); renderSidebarSessions(); renderSessionsList(); showToast('已清空当前会话'); }
  });
  $('history-search-input').addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      const q = $('history-search-input').value.trim();
      $('btn-clear-search').style.display = q ? 'inline-flex' : 'none';
      const box = $('search-results-box');
      if (!q) { box.style.display = 'none'; box.innerHTML = ''; return; }
      const r = await fetch(`/api/rp/history/search?q=${encodeURIComponent(q)}`);
      const d = await r.json();
      box.style.display = 'flex'; box.innerHTML = '';
      (d.hits || []).forEach((h) => {
        const el = document.createElement('div');
        el.className = 'list-card'; el.style.cursor = 'pointer';
        el.innerHTML = `<div class="panel-label" style="color:var(--md-primary);">${escapeHtml(h.session_title)} · ${h.role === 'user' ? getUserName() : getCharName()}</div><div style="font-size:12.5px;">${escapeHtml(h.snippet)}</div>`;
        el.addEventListener('click', () => activateSession(h.session_id, h.message_id));
        box.appendChild(el);
      });
      if (!(d.hits || []).length) box.innerHTML = '<div class="empty-box" style="padding:10px;">无匹配记录</div>';
    }, 220);
  });
  $('btn-clear-search').addEventListener('click', () => { $('history-search-input').value = ''; $('history-search-input').dispatchEvent(new Event('input')); });
  $('btn-refresh-archives').addEventListener('click', loadArchivesList);
  $('btn-close-archive-preview').addEventListener('click', () => { currentPreviewArchive = ''; $('archive-preview-wrap').style.display = 'none'; });
  $('btn-import-archive').addEventListener('click', async () => {
    if (!currentPreviewArchive) return;
    const r = await fetch('/api/rp/archives/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ filename: currentPreviewArchive }) });
    if (r.ok) { const d = await r.json(); rpState.active_session_id = d.active_session_id; rpState.active_session = d.active_session; rpState.sessions = d.sessions; renderChat(); renderSidebarSessions(); closeModal('history-modal'); showToast('已导入会话'); }
  });

  $('btn-save-doc').addEventListener('click', async () => {
    if (!currentDocPath) return;
    const r = await fetch('/api/rp/doc', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: currentDocPath, content: $('doc-editor').value }) });
    const d = await r.json();
    if (r.ok) { if (d.status_info) { rpState.status_info = d.status_info; syncWorkspaceChrome(); } showToast(`已保存 ${currentDocPath}`); }
    else showToast(d.error || '保存失败');
  });

  $('btn-pick-wp').addEventListener('click', () => $('wp-file-input').click());
  $('wp-file-input').addEventListener('change', (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    pendingWpFile = f;
    $('wp-upload-name').value = f.name.replace(/\.[^.]+$/, '').slice(0, 60);
    $('wp-upload-bar').style.display = 'flex';
  });
  $('btn-cancel-upload').addEventListener('click', () => { pendingWpFile = null; $('wp-upload-bar').style.display = 'none'; });
  $('btn-confirm-upload').addEventListener('click', async () => {
    if (!pendingWpFile) return;
    const fd = new FormData(); fd.append('file', pendingWpFile); fd.append('name', $('wp-upload-name').value.trim()); fd.append('activate', '1');
    const r = await fetch('/api/wallpapers', { method: 'POST', body: fd });
    const d = await r.json();
    if (r.ok) { applyWpState(d.state); pendingWpFile = null; $('wp-upload-bar').style.display = 'none'; showToast('壁纸已保存并启用'); }
  });
  $('btn-avatar-to-wp').addEventListener('click', async () => {
    const r = await fetch('/api/rp/workspaces/avatar/to_wallpaper', { method: 'POST' });
    const d = await r.json();
    if (r.ok) { applyWpState(d.state); showToast('已将当前角色封面设为弥散壁纸'); }
    else showToast(d.error || '当前工作区没有角色封面');
  });
  $('btn-clear-wp').addEventListener('click', () => updateWpSettings({ active_id: null }));
  document.querySelectorAll('.wp-mode-btn').forEach((b) => b.addEventListener('click', () => updateWpSettings({ fit_mode: b.getAttribute('data-mode') })));
  $('wp-dim-slider').addEventListener('input', (e) => { $('wp-dim-val').textContent = `${e.target.value}%`; document.documentElement.style.setProperty('--bg-dim', String(Number(e.target.value) / 100)); });
  $('wp-dim-slider').addEventListener('change', (e) => updateWpSettings({ dim: Number(e.target.value) / 100 }));
  $('wp-pos-y-slider').addEventListener('input', (e) => { $('wp-pos-y-val').textContent = `${e.target.value}%`; document.documentElement.style.setProperty('--ambient-pos-y', `${e.target.value}%`); });
  $('wp-pos-y-slider').addEventListener('change', (e) => updateWpSettings({ ambient_pos_y: Number(e.target.value) }));
  $('wp-blur-slider').addEventListener('input', (e) => { $('wp-blur-val').textContent = `${e.target.value}px`; document.documentElement.style.setProperty('--ambient-blur', `${e.target.value}px`); });
  $('wp-blur-slider').addEventListener('change', (e) => updateWpSettings({ ambient_blur: Number(e.target.value) }));
  $('wp-feather-slider').addEventListener('input', (e) => { $('wp-feather-val').textContent = `${e.target.value}%`; document.documentElement.style.setProperty('--ambient-feather', `${e.target.value}%`); });
  $('wp-feather-slider').addEventListener('change', (e) => updateWpSettings({ ambient_feather: Number(e.target.value) }));
  $('btn-reset-ambient').addEventListener('click', () => { resetAmbientTransform(); updateWpSettings({ dim: AMBIENT_DEFAULTS.dim, ambient_pos_y: AMBIENT_DEFAULTS.posY, ambient_blur: AMBIENT_DEFAULTS.blur, ambient_feather: AMBIENT_DEFAULTS.feather }); });
  $('ambient-hud-reset').addEventListener('click', resetAmbientTransform);

  // Alt+Wheel Desktop & Pinch Mobile Ambient Wallpaper Zoom
  window.addEventListener('keydown', (e) => { if (e.key === 'Alt') isAlt = true; });
  window.addEventListener('keyup', (e) => { if (e.key === 'Alt') { isAlt = false; isDrag = false; document.body.classList.remove('ambient-inspecting'); } });
  window.addEventListener('wheel', (e) => {
    if (!isAlt || !isAmbientActive()) return;
    e.preventDefault();
    currentScale = Math.min(3.5, Math.max(1, currentScale * (e.deltaY < 0 ? 1.12 : 0.88)));
    if (currentScale <= 1.01) resetAmbientTransform();
    else { applyAmbientTransform(true); $('ambient-hud-scale').textContent = `${currentScale.toFixed(1)}x`; $('ambient-zoom-hud').classList.add('visible'); }
  }, { passive: false });
  window.addEventListener('touchstart', (e) => {
    if (!isAmbientActive()) return;
    if (e.touches.length === 2) {
      isPinch = true;
      pinchDist = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
      pinchScale = currentScale;
      pinchCX = (e.touches[0].clientX + e.touches[1].clientX) / 2;
      pinchCY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
      itX = tx; itY = ty;
      document.body.classList.add('ambient-inspecting');
    } else if (e.touches.length === 1 && currentScale > 1.05) {
      const now = Date.now();
      if (now - lastTap < 300) { resetAmbientTransform(); lastTap = 0; }
      else lastTap = now;
    }
  }, { passive: true });
  window.addEventListener('touchmove', (e) => {
    if (!isPinch || e.touches.length !== 2 || !isAmbientActive()) return;
    if (e.cancelable) e.preventDefault();
    const d = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    const cx = (e.touches[0].clientX + e.touches[1].clientX) / 2;
    const cy = (e.touches[0].clientY + e.touches[1].clientY) / 2;
    if (pinchDist > 0) {
      currentScale = Math.min(3.5, Math.max(1, pinchScale * (d / pinchDist)));
      tx = itX + (cx - pinchCX); ty = itY + (cy - pinchCY);
      applyAmbientTransform(true);
      $('ambient-hud-scale').textContent = `${currentScale.toFixed(1)}x`;
      $('ambient-zoom-hud').classList.add('visible');
    }
  }, { passive: false });
  window.addEventListener('touchend', (e) => {
    if (isPinch && e.touches.length < 2) {
      isPinch = false;
      document.body.classList.remove('ambient-inspecting');
      clearTimeout(hudHideTimer);
      hudHideTimer = setTimeout(() => { if (currentScale <= 1.01) $('ambient-zoom-hud').classList.remove('visible'); }, 2200);
    }
  }, { passive: true });

  // Local 5s cache warmth countdown tick
  setInterval(() => { if (cacheShieldState && cacheShieldState.conversation_id) renderCacheShieldUI(); }, 5000);

  // Boot
  fetchWallpapers();
  bootstrapRp();
})();
