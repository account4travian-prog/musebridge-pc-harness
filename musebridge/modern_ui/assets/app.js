(() => {
  'use strict';

  let bridge = null;
  let state = null;
  let activeDrawerTab = 'diffs';
  let drawerOpen = false;
  let selectedRunId = null;
  let selectedDiffFile = null;
  let selectedDiffText = '';
  let selectedTermId = null;
  let toolAccordionOpen = false;
  let lastRenderedCid = null;
  let lastMsgCount = 0;
  let lastSidebarKey = '';
  let lastChatKey = '';
  let draftTimer = null;
  let completerItems = [];
  let completerIndex = 0;
  let completerRange = null;

  const SLASH_COMMANDS = [
    { cmd: '/remote project', desc: 'Enable Phone Access (Code)' },
    { cmd: '/remote desktop', desc: 'Enable Phone Access (Full PC)' },
    { cmd: '/remote off', desc: 'Disable Phone Access' },
    { cmd: '/voice', desc: 'Start or hang up live voice call' },
    { cmd: '/theme dark', desc: 'Switch to Obsidian Dark theme' },
    { cmd: '/theme light', desc: 'Switch to Warm Light theme' },
    { cmd: '/drawer', desc: 'Toggle Workspace Drawer (Ctrl+I)' },
    { cmd: '/link-chat', desc: 'Link an Android side-chat by ID' },
    { cmd: '/sync-chats', desc: 'Sync Android side-chats from VM' },
    { cmd: '/sync-avatar', desc: 'Sync Atlas avatar from VM' },
    { cmd: '/look', desc: 'Show Atlas the area under cursor (Ctrl+Alt+L)' },
    { cmd: '/companion parked', desc: 'Companion Mode: Parked (Quiet)' },
    { cmd: '/companion copilot', desc: 'Companion Mode: Co-Pilot' },
    { cmd: '/companion live', desc: 'Companion Mode: Active Live' },
    { cmd: '/stop', desc: 'Stop all local work' },
    { cmd: '/resume', desc: 'Resume local work' },
  ];

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function toast(text, kind = 'info') {
    const stack = $('toastStack');
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = text;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  async function callBridge(method, ...args) {
    if (!bridge || typeof bridge[method] !== 'function') return { ok: false, error: 'Bridge unavailable' };
    const raw = await new Promise((resolve) => {
      bridge[method](...args, (res) => resolve(res));
    });
    try {
      const parsed = JSON.parse(raw);
      if (parsed && parsed.ok === false && parsed.error) {
        toast(parsed.error, 'error');
      }
      return parsed;
    } catch {
      return { ok: false, error: 'Invalid response' };
    }
  }

  // --- Minimal Safe Markdown Renderer ---
  function renderMarkdown(text) {
    const codeBlocks = [];
    const src = String(text ?? '').replace(/```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push({ lang: lang || 'code', code: code.replace(/\n$/, '') });
      return `@@CODE_BLOCK_${idx}@@`;
    });

    const lines = src.split('\n');
    const out = [];
    let inList = false;

    const inline = (line) => {
      let s = esc(line);
      s = s.replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`);
      s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      s = s.replace(/\*([^*]+)\*/g, '<em>$1</em>');
      s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>');
      return s;
    };

    for (const line of lines) {
      const codeMatch = line.match(/^@@CODE_BLOCK_(\d+)@@$/);
      if (codeMatch) {
        if (inList) { out.push('</ul>'); inList = false; }
        const blk = codeBlocks[Number(codeMatch[1])];
        const b64 = btoa(unescape(encodeURIComponent(blk.code)));
        out.push(
          `<div class="code-block-wrap">` +
          `<div class="code-block-head"><span>${esc(blk.lang)}</span>` +
          `<button class="mini-ghost-btn copy-code-btn" data-code="${b64}">Copy</button></div>` +
          `<pre><code>${esc(blk.code)}</code></pre></div>`
        );
        continue;
      }
      if (/^###\s+/.test(line)) { if (inList) { out.push('</ul>'); inList = false; } out.push(`<h3>${inline(line.slice(4))}</h3>`); continue; }
      if (/^##\s+/.test(line)) { if (inList) { out.push('</ul>'); inList = false; } out.push(`<h2>${inline(line.slice(3))}</h2>`); continue; }
      if (/^#\s+/.test(line)) { if (inList) { out.push('</ul>'); inList = false; } out.push(`<h1>${inline(line.slice(2))}</h1>`); continue; }
      if (/^>\s+/.test(line)) { if (inList) { out.push('</ul>'); inList = false; } out.push(`<blockquote>${inline(line.slice(2))}</blockquote>`); continue; }
      if (/^[-*]\s+/.test(line)) {
        if (!inList) { out.push('<ul>'); inList = true; }
        out.push(`<li>${inline(line.slice(2))}</li>`);
        continue;
      }
      if (inList) { out.push('</ul>'); inList = false; }
      if (!line.trim()) { continue; }
      out.push(`<p>${inline(line)}</p>`);
    }
    if (inList) out.push('</ul>');
    return out.join('');
  }

  // --- Popovers & Modals ---
  function closePopover() {
    $('popover').classList.add('hidden');
    $('popover').innerHTML = '';
  }

  function showPopover(anchorEl, buildFn) {
    const pop = $('popover');
    pop.innerHTML = '';
    buildFn(pop);
    pop.classList.remove('hidden');
    const rect = anchorEl.getBoundingClientRect();
    const pw = pop.offsetWidth || 260;
    const ph = pop.offsetHeight || 200;
    const left = Math.min(window.innerWidth - pw - 12, Math.max(12, rect.left));
    const top = rect.bottom + 6 + ph > window.innerHeight ? Math.max(12, rect.top - ph - 6) : rect.bottom + 6;
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  }

  function closeModal() {
    $('modalBackdrop').classList.add('hidden');
    $('modalCard').innerHTML = '';
  }

  function openModal(buildFn) {
    closePopover();
    const card = $('modalCard');
    card.innerHTML = '';
    buildFn(card);
    $('modalBackdrop').classList.remove('hidden');
  }

  // --- Rendering ---
  function renderAll() {
    if (!state) return;
    document.documentElement.setAttribute('data-theme', state.theme || 'dark');
    renderSidebar();
    renderTopbar();
    renderVoiceBar();
    renderChat();
    renderQueueBanner();
    renderAttachments();
    if (drawerOpen) renderDrawer();
  }

  function renderSidebar() {
    const container = $('sidebarScroll');
    const q = $('sidebarSearch').value.trim().toLowerCase();
    const sb = state.sidebar;
    const curId = state.current.id;
    const conn = state.connection;

    // Footer status always stays crisp
    const pill = $('btnConnPill');
    pill.className = `conn-pill ${conn.connected ? 'connected' : conn.connecting ? 'connecting' : ''}`;
    $('connLabel').textContent = conn.label;

    const sbKey = JSON.stringify([q, curId, state.liveSlots, sb, state.avatarUrl.length]);
    if (sbKey === lastSidebarKey) return;
    lastSidebarKey = sbKey;

    const parts = [];

    const matches = (item) => !q || item.title.toLowerCase().includes(q);
    const badgeHtml = (c) => {
      if (c.isVoice) return '<span class="nav-badge live">Voice</span>';
      if (c.isWorking) return '<span class="nav-badge">Working</span>';
      if (c.queued > 0) return `<span class="nav-badge warn">${c.queued} queued</span>`;
      if (c.isLive) return '<span class="nav-badge live">Live</span>';
      return '';
    };

    const navButton = (c, opts = {}) => {
      const active = c.id === curId ? 'active' : '';
      const av = opts.isMain && state.avatarUrl
        ? `<img class="nav-avatar" src="${esc(state.avatarUrl)}" alt="Atlas" />`
        : `<svg viewBox="0 0 24 24"><path d="M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 3V6a2 2 0 0 1 2-2z"/></svg>`;
      const moreBtn = opts.isMain ? '' : `<button class="nav-more" data-cid="${esc(c.id)}" title="Options">•••</button>`;
      return `<div class="nav-item ${active}" role="button" tabindex="0" data-select="${esc(c.id)}">${av}<span class="nav-label">${esc(c.title)}</span>${badgeHtml(c)}${moreBtn}</div>`;
    };

    // Live & Shared
    parts.push(`<div class="nav-section"><div class="nav-section-head"><span>Live &amp; Shared</span><span>${state.liveSlots.used}/${state.liveSlots.limit}</span></div>`);
    if (matches(sb.main)) parts.push(navButton(sb.main, { isMain: true }));
    for (const c of sb.live) {
      if (matches(c)) parts.push(navButton(c));
    }
    parts.push('</div>');

    // Android Side-Chats
    const androidVisible = sb.android.filter(matches);
    parts.push(
      `<div class="nav-section"><div class="nav-section-head"><span>Android Side-Chats</span>` +
      `<div class="nav-section-actions"><button id="btnLinkAndroid">+ Link</button><button id="btnSyncAndroid" title="Sync from Atlas VM">↻</button></div></div>`
    );
    if (androidVisible.length) {
      for (const c of androidVisible) parts.push(navButton(c));
    } else {
      parts.push('<div style="padding:4px 10px;font-size:12px;color:var(--ink-muted);">No linked Android chats yet</div>');
    }
    parts.push('</div>');

    // Projects
    parts.push(
      `<div class="nav-section"><div class="nav-section-head"><span>Projects</span>` +
      `<div class="nav-section-actions"><button id="btnAddProject">+ Folder</button></div></div>`
    );
    for (const proj of sb.projects) {
      const projChats = proj.chats.filter((c) => !q || c.title.toLowerCase().includes(q) || proj.name.toLowerCase().includes(q));
      if (q && !projChats.length) continue;
      parts.push(
        `<div class="project-group"><div class="project-head" title="${esc(proj.root)}">` +
        `<div class="project-head-left"><svg viewBox="0 0 24 24"><path d="M3 7V5h7l2 2h9v12H3z"/></svg><span>${esc(proj.name)}</span></div>` +
        `<button class="mini-ghost-btn new-in-proj" data-pid="${esc(proj.id)}" title="New chat in ${esc(proj.name)}">+</button></div>`
      );
      for (const c of projChats) parts.push(navButton(c));
      parts.push('</div>');
    }
    const standalone = sb.standalone.filter((c) => !c.isRemote && matches(c));
    if (standalone.length) {
      parts.push('<div class="project-group"><div class="project-head"><span>Other Conversations</span></div>');
      for (const c of standalone) parts.push(navButton(c));
      parts.push('</div>');
    }
    parts.push('</div>');

    container.innerHTML = parts.join('');

    // Bind dynamic sidebar buttons
    container.querySelectorAll('[data-select]').forEach((el) => {
      el.addEventListener('click', (e) => {
        if (e.target.closest('.nav-more')) return;
        callBridge('selectConversation', el.dataset.select);
      });
    });
    container.querySelectorAll('.nav-more').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const cid = btn.dataset.cid;
        showPopover(btn, (pop) => {
          pop.innerHTML =
            `<button class="pop-item" data-act="rename">Rename…</button>` +
            `<button class="pop-item" data-act="handoff">Handoff to new chat</button>` +
            `<button class="pop-item" data-act="worktree">Create Git worktree…</button>` +
            `<div class="pop-sep"></div>` +
            `<button class="pop-item" style="color:var(--rose)" data-act="archive">Archive</button>`;
          pop.querySelector('[data-act="rename"]').onclick = () => { closePopover(); promptRename(cid); };
          pop.querySelector('[data-act="handoff"]').onclick = () => { closePopover(); callBridge('handoffChat', cid, ''); };
          pop.querySelector('[data-act="worktree"]').onclick = () => { closePopover(); openWorktreeModal(cid); };
          pop.querySelector('[data-act="archive"]').onclick = () => { closePopover(); callBridge('archiveConversation', cid); };
        });
      });
    });
    container.querySelectorAll('.new-in-proj').forEach((btn) => {
      btn.addEventListener('click', () => callBridge('newConversation', btn.dataset.pid));
    });
    const linkBtn = $('btnLinkAndroid');
    if (linkBtn) linkBtn.onclick = openLinkAndroidModal;
    const syncBtn = $('btnSyncAndroid');
    if (syncBtn) syncBtn.onclick = () => callBridge('syncRemoteChats');
    const addProjBtn = $('btnAddProject');
    if (addProjBtn) addProjBtn.onclick = () => callBridge('createProjectDialog');
  }

  function renderTopbar() {
    const cur = state.current;
    $('btnChatTitle').textContent = cur.title;
    $('folderPillText').textContent = cur.project ? cur.project.name : 'Attach folder…';
    $('btnFolderPill').title = cur.project ? cur.project.root : 'Attach a PC project folder to this conversation';

    document.querySelectorAll('#modeSegmented button').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.mode === cur.mode);
    });

    const rm = state.remoteMode;
    const phoneBtn = $('btnPhoneAccess');
    const rmNames = { read_only: 'Ask', project: 'Code', desktop: 'Full PC' };
    phoneBtn.classList.toggle('remote-on', rm.enabled);
    $('phoneAccessText').textContent = rm.enabled ? `Phone: ${rmNames[rm.profile] || rm.profile}` : 'Phone: Off';

    const voiceBtn = $('btnVoice');
    voiceBtn.classList.toggle('voice-on', state.voice.active);
    $('voiceBtnText').textContent = state.voice.active ? 'In Call' : 'Voice';

    const stopBtn = $('btnStopWork');
    stopBtn.className = state.paused ? 'pill-btn paused-pill' : 'pill-btn danger-pill';
    $('stopWorkText').textContent = state.paused ? 'Resume Work' : 'Stop';

    $('btnToggleDrawer').classList.toggle('active', drawerOpen);
    $('activityHint').textContent = state.activityText || '';
    $('btnQueue').disabled = cur.isMain;
    $('btnSend').disabled = cur.pendingSend;
  }

  function renderVoiceBar() {
    const bar = $('voiceBar');
    if (!state.voice.active) {
      bar.classList.add('hidden');
      return;
    }
    bar.classList.remove('hidden');
    $('voiceBarStatus').textContent = `Live voice call · ${state.voice.conversationTitle || 'Dedicated chat'}`;
    $('btnVoiceMute').textContent = state.voice.muted ? 'Unmute' : 'Mute';
  }

  function renderChat() {
    const cur = state.current;
    const container = $('chatContainer');
    const scroll = $('chatScroll');
    const wasAtBottom = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 60;

    // Preserve composer draft when switching conversations.
    const textarea = $('composerInput');
    if (lastRenderedCid !== cur.id) {
      textarea.value = cur.draft || '';
      autoSizeTextarea();
      selectedRunId = cur.latestRun ? cur.latestRun.id : null;
      selectedDiffFile = null;
      selectedDiffText = '';
    }

    const lastMsg = cur.messages.length ? cur.messages[cur.messages.length - 1] : null;
    const runObj = cur.latestRun;
    const chatKey = JSON.stringify([
      cur.id,
      cur.messages.length,
      cur.totalMessages || cur.messages.length,
      Boolean(cur.hasEarlierMessages),
      lastMsg ? lastMsg.id : '',
      lastMsg && lastMsg.text ? lastMsg.text.length : 0,
      runObj ? runObj.id : '',
      runObj ? runObj.state : '',
      runObj ? runObj.toolCalls.length : 0,
      runObj ? runObj.files.length : 0,
      toolAccordionOpen,
      state.theme,
      state.avatarUrl.length,
      cur.project ? cur.project.id : '',
      state.remoteMode.enabled,
    ]);
    if (chatKey === lastChatKey && lastRenderedCid === cur.id) return;
    lastChatKey = chatKey;

    if (!cur.messages.length && !cur.latestRun) {
      const av = state.avatarUrl ? `<img class="empty-avatar" src="${esc(state.avatarUrl)}" alt="Atlas" />` : '';
      container.innerHTML =
        `<div class="empty-state">${av}` +
        `<h1>${cur.project ? `Working in ${esc(cur.project.name)}` : `Chat with ${esc(state.connection.museName)}`}</h1>` +
        `<p>${cur.isMain ? 'Your shared Atlas thread synced with the mobile app.' : 'Project-scoped thread with local file, shell, and visual tools.'}</p>` +
        `<div class="quick-cards">` +
        `<button class="quick-card" id="qcFolder"><strong>Attach a folder</strong><span>Give Atlas a local workspace to read and edit</span></button>` +
        `<button class="quick-card" id="qcPhone"><strong>Phone Remote Access</strong><span>Let Android Muse Agent control your PC (${state.remoteMode.enabled ? 'ON' : 'OFF'})</span></button>` +
        `<button class="quick-card" id="qcAvatar"><strong>Sync Atlas Avatar</strong><span>Pull Atlas's latest look &amp; props from the VM</span></button>` +
        `<button class="quick-card" id="qcAndroid"><strong>Link Android Side-Chat</strong><span>Bring mobile side conversations into MuseBridge</span></button>` +
        `</div></div>`;
      $('qcFolder').onclick = () => callBridge('createWorkspaceFromFolder', cur.id);
      $('qcPhone').onclick = () => $('btnPhoneAccess').click();
      $('qcAvatar').onclick = () => callBridge('syncAtlasAvatar');
      $('qcAndroid').onclick = openLinkAndroidModal;
      lastRenderedCid = cur.id;
      lastMsgCount = 0;
      return;
    }

    const html = [];
    if (cur.hasEarlierMessages) {
      const remaining = Math.max(0, (cur.totalMessages || 0) - cur.messages.length);
      html.push(
        `<div style="display:flex;justify-content:center;margin:2px 0 10px;">` +
        `<button class="mini-btn" id="btnLoadEarlier">Load earlier messages (${remaining} older)</button></div>`
      );
    }
    for (const m of cur.messages) {
      if (m.rawRole === 'You') {
        const att = m.attachmentName ? `<div class="msg-attachment-tag">📎 ${esc(m.attachmentName)}</div>` : '';
        html.push(`<div class="msg-row user"><div class="msg-bubble-user">${esc(m.text)}${att}</div></div>`);
      } else {
        const av = state.avatarUrl ? `<img class="msg-avatar" src="${esc(state.avatarUrl)}" alt="Atlas" />` : '';
        html.push(
          `<div class="msg-row assistant">${av}` +
          `<div class="msg-assistant"><div class="msg-sender">${esc(m.role)}</div>` +
          `<div class="md-body">${renderMarkdown(m.text)}</div></div></div>`
        );
      }
    }

    const run = cur.latestRun;
    if (run && (run.toolCalls.length || run.files.length)) {
      const activeRun = ['sending', 'acknowledged', 'local'].includes(run.state);
      const icon = activeRun ? '⚡' : run.state === 'failed' ? '⚠' : '✓';
      const stepsHtml = run.toolCalls.map((tc) => {
        const cls = tc.state === 'succeeded' ? 'ok' : (tc.state === 'failed' || tc.state === 'unknown') ? 'err' : 'run';
        const dur = tc.duration_s != null ? `${tc.duration_s}s` : '';
        return `<div class="tool-step-row"><span class="tool-step-name">${esc(tc.tool)}</span><span><span style="color:var(--ink-muted);margin-right:8px;">${esc(dur)}</span><span class="step-badge ${cls}">${esc(tc.state)}</span></span></div>`;
      }).join('');
      html.push(
        `<div class="tool-card">` +
        `<button class="tool-card-head" id="btnToggleSteps"><div class="tool-card-left"><span>${icon}</span>` +
        `<span>${run.toolCalls.length} tool step(s) · ${esc(run.label)}</span></div>` +
        `<div class="tool-card-actions"><span class="mini-btn" id="btnJumpDiffs">View Diffs (${run.files.length})</span>` +
        `<span>${toolAccordionOpen ? '▴' : '▾'}</span></div></button>` +
        (toolAccordionOpen ? `<div class="tool-card-body">${stepsHtml || '<span style="color:var(--ink-muted)">No tool calls logged.</span>'}</div>` : '') +
        `</div>`
      );
    }

    container.innerHTML = html.join('');
    const earlierBtn = $('btnLoadEarlier');
    if (earlierBtn) {
      earlierBtn.onclick = () => callBridge('loadEarlierMessages', cur.id);
    }
    container.querySelectorAll('.copy-code-btn').forEach((btn) => {
      btn.onclick = () => {
        const decoded = decodeURIComponent(escape(atob(btn.dataset.code)));
        callBridge('copyText', decoded);
      };
    });
    const toggleBtn = $('btnToggleSteps');
    if (toggleBtn) {
      toggleBtn.onclick = (e) => {
        if (e.target.id === 'btnJumpDiffs') {
          openDrawer('diffs');
          return;
        }
        toolAccordionOpen = !toolAccordionOpen;
        renderChat();
      };
    }

    if (lastRenderedCid !== cur.id || (wasAtBottom && cur.messages.length !== lastMsgCount)) {
      scroll.scrollTop = scroll.scrollHeight;
    }
    lastRenderedCid = cur.id;
    lastMsgCount = cur.messages.length;
  }

  function renderQueueBanner() {
    const q = state.current.queue;
    const banner = $('queueBanner');
    const pending = q.items.filter((i) => i.state === 'pending' || i.state === 'unknown');
    if (!pending.length) {
      banner.classList.add('hidden');
      return;
    }
    banner.classList.remove('hidden');
    const stateLabel = q.enabled ? 'Auto-sending after active turn' : 'Paused';
    banner.innerHTML =
      `<span><strong>${pending.length} queued</strong> · ${stateLabel}</span>` +
      `<div style="display:flex;gap:6px;">` +
      (q.enabled ? `<button class="mini-btn" id="qHoldBtn">Hold</button>` : `<button class="mini-btn primary" id="qResumeBtn">Resume</button>`) +
      `<button class="mini-btn" id="qManageBtn">Manage</button></div>`;
    if ($('qHoldBtn')) $('qHoldBtn').onclick = () => callBridge('holdQueue', state.current.id);
    if ($('qResumeBtn')) $('qResumeBtn').onclick = () => callBridge('resumeQueue', state.current.id);
    if ($('qManageBtn')) $('qManageBtn').onclick = openQueueModal;
  }

  function renderAttachments() {
    const att = state.current.attachments;
    const row = $('attachmentChips');
    const chips = [];
    if (att.image) chips.push(`<span class="att-chip">🖼 ${esc(att.image.filename)}</span>`);
    for (const d of att.documents) chips.push(`<span class="att-chip">📄 ${esc(d.filename)}</span>`);
    if (!chips.length) {
      row.classList.add('hidden');
      row.innerHTML = '';
      return;
    }
    row.classList.remove('hidden');
    row.innerHTML = chips.join('') + `<button class="mini-ghost-btn" id="btnClearAtts">Remove ×</button>`;
    $('btnClearAtts').onclick = () => callBridge('removeAttachments', state.current.id);
  }

  // --- Right Workspace Drawer ---
  function openDrawer(tab) {
    drawerOpen = true;
    if (tab) activeDrawerTab = tab;
    $('drawer').classList.remove('hidden');
    $('btnToggleDrawer').classList.add('active');
    document.querySelectorAll('.drawer-tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === activeDrawerTab));
    renderDrawer();
  }

  function closeDrawer() {
    drawerOpen = false;
    $('drawer').classList.add('hidden');
    $('btnToggleDrawer').classList.remove('active');
  }

  function renderDiffHtml(diffText) {
    return esc(diffText).split('\n').map((line) => {
      if (line.startsWith('+') && !line.startsWith('+++')) return `<span class="diff-add">${line}</span>`;
      if (line.startsWith('-') && !line.startsWith('---')) return `<span class="diff-del">${line}</span>`;
      if (line.startsWith('@@')) return `<span class="diff-hunk">${line}</span>`;
      return `<span>${line}\n</span>`;
    }).join('');
  }

  async function renderDrawer() {
    const body = $('drawerBody');
    const cur = state.current;
    if (activeDrawerTab === 'diffs') {
      const runs = cur.runs || [];
      if (!selectedRunId && runs.length) selectedRunId = runs[0].id;
      let runData = cur.latestRun && cur.latestRun.id === selectedRunId ? cur.latestRun : null;
      if (selectedRunId && !runData) {
        const res = await callBridge('getRunDetails', cur.id, selectedRunId);
        if (res.ok) runData = res.run;
      }
      const runOpts = runs.map((r) => `<option value="${esc(r.id)}" ${r.id === selectedRunId ? 'selected' : ''}>${esc(r.label)} · ${esc(r.id.slice(0, 8))}</option>`).join('');
      const files = runData ? runData.files : [];
      const filesHtml = files.length
        ? files.map((f) => `<button class="pop-item diff-file-btn" data-path="${esc(f.path)}"><span>${esc(f.path)}</span><span class="step-badge ${f.restored ? 'ok' : 'run'}">${f.restored ? 'Restored' : esc(f.kind)}</span></button>`).join('')
        : '<div style="color:var(--ink-muted);font-size:12.5px;">No file edits in this run.</div>';
      const jobsHtml = (runData && runData.jobs.length)
        ? runData.jobs.map((j) => `<div class="drawer-card"><div style="display:flex;justify-content:space-between;font-size:12px;"><strong>Job ${esc(j.job_id.slice(0, 8))}</strong><span>exit ${j.exit_code ?? '—'}</span></div><pre class="diff-view" style="max-height:140px">${esc(j.output || '(no output)')}</pre></div>`).join('')
        : '';
      const activeFileObj = files.find((f) => f.path === selectedDiffFile) || files[0] || null;
      if (activeFileObj && activeFileObj.path !== selectedDiffFile) {
        selectedDiffFile = activeFileObj.path;
        const dRes = await callBridge('getFileDiff', cur.id, activeFileObj.run_id, activeFileObj.path);
        selectedDiffText = dRes.ok ? dRes.diff : '';
      }
      body.innerHTML =
        `<div class="drawer-card"><label style="font-size:11.5px;color:var(--ink-muted);font-weight:600">Run</label>` +
        `<select id="selDrawerRun">${runOpts || '<option>No runs yet</option>'}</select>` +
        `<div style="display:flex;flex-direction:column;gap:2px;">${filesHtml}</div></div>` +
        (activeFileObj ? `<div class="drawer-card"><div style="display:flex;justify-content:space-between;align-items:center;"><strong>${esc(activeFileObj.path)}</strong>` +
          `<button class="mini-btn" id="btnRestoreFile" ${activeFileObj.restored ? 'disabled' : ''}>Restore</button></div>` +
          `<pre class="diff-view">${renderDiffHtml(selectedDiffText || 'Select a file to inspect diff.')}</pre></div>` : '') +
        jobsHtml;
      if ($('selDrawerRun')) $('selDrawerRun').onchange = (e) => { selectedRunId = e.target.value; selectedDiffFile = null; renderDrawer(); };
      body.querySelectorAll('.diff-file-btn').forEach((btn) => {
        btn.onclick = async () => {
          selectedDiffFile = btn.dataset.path;
          const dRes = await callBridge('getFileDiff', cur.id, runData.id, selectedDiffFile);
          selectedDiffText = dRes.ok ? dRes.diff : '';
          renderDrawer();
        };
      });
      if ($('btnRestoreFile') && activeFileObj) {
        $('btnRestoreFile').onclick = () => callBridge('restoreFile', cur.id, activeFileObj.run_id, activeFileObj.path, activeFileObj.edit_id);
      }
      return;
    }

    if (activeDrawerTab === 'terminal') {
      const terms = state.terminals || [];
      if (!selectedTermId && terms.length) selectedTermId = terms[0].terminal_id;
      const active = terms.find((t) => t.terminal_id === selectedTermId) || terms[0] || null;
      const opts = terms.map((t) => `<option value="${esc(t.terminal_id)}" ${active && t.terminal_id === active.terminal_id ? 'selected' : ''}>${esc(t.program)} · ${esc(t.terminal_id.slice(0, 8))} (${esc(t.state)})</option>`).join('');
      body.innerHTML =
        `<div style="display:flex;gap:6px;"><select id="selTerm" style="flex:1">${opts || '<option>No terminal</option>'}</select>` +
        `<button class="mini-btn primary" id="btnTermNew">New</button>` +
        `<button class="mini-btn danger" id="btnTermStop" ${active ? '' : 'disabled'}>Stop</button></div>` +
        `<pre class="terminal-screen" id="termScreen">${esc(active ? active.output : 'Click New to open a PowerShell session in this workspace.')}</pre>` +
        `<div style="display:flex;gap:6px;"><input id="termInput" type="text" style="flex:1;padding:7px 10px" placeholder="Send command + Enter…" ${active ? '' : 'disabled'} />` +
        `<button class="mini-btn" id="btnTermSend" ${active ? '' : 'disabled'}>Run</button></div>`;
      const scr = $('termScreen');
      if (scr) scr.scrollTop = scr.scrollHeight;
      if ($('selTerm')) $('selTerm').onchange = (e) => { selectedTermId = e.target.value; renderDrawer(); };
      $('btnTermNew').onclick = () => callBridge('terminalStart', cur.id);
      if ($('btnTermStop') && active) $('btnTermStop').onclick = () => callBridge('terminalStop', cur.id, active.terminal_id);
      const sendTerm = async () => {
        const val = $('termInput').value;
        if (!active || !val) return;
        $('termInput').value = '';
        await callBridge('terminalSend', cur.id, active.terminal_id, val + '\r');
      };
      if ($('btnTermSend')) $('btnTermSend').onclick = sendTerm;
      if ($('termInput')) $('termInput').onkeydown = (e) => { if (e.key === 'Enter') sendTerm(); };
      return;
    }

    if (activeDrawerTab === 'plan') {
      const p = cur.plan;
      const tasks = cur.tasks || [];
      const tasksHtml = tasks.length
        ? tasks.map((t) => `<div style="display:flex;justify-content:space-between;font-size:12.5px;padding:4px 0;"><span>${esc(t.title)}</span><span class="step-badge ${t.state === 'complete' ? 'ok' : 'run'}">${esc(t.state)}</span></div>`).join('')
        : '<div style="color:var(--ink-muted);font-size:12px;">No structured tasks yet.</div>';
      body.innerHTML =
        `<div class="drawer-card"><div class="form-field"><label>Goal</label><input id="planGoal" type="text" value="${esc(p.goal)}" placeholder="What should Atlas achieve?" /></div>` +
        `<div class="form-field"><label>Status</label><select id="planState">${['idle', 'active', 'paused', 'complete', 'blocked'].map((s) => `<option value="${s}" ${p.goalState === s ? 'selected' : ''}>${s}</option>`).join('')}</select></div>` +
        `<div class="form-field"><label>Checklist / Plan (Markdown)</label><textarea id="planText" rows="7">${esc(p.plan)}</textarea></div>` +
        `<div style="display:flex;gap:8px;"><button class="mini-btn" id="btnSavePlan">Save</button><button class="mini-btn primary" id="btnContinueGoal">Continue Goal</button></div></div>` +
        `<div class="drawer-card"><strong>Tasks (${tasks.length})</strong>${tasksHtml}</div>`;
      $('btnSavePlan').onclick = () => callBridge('savePlan', cur.id, $('planGoal').value, $('planState').value, $('planText').value);
      $('btnContinueGoal').onclick = async () => {
        await callBridge('savePlan', cur.id, $('planGoal').value, $('planState').value, $('planText').value);
        await callBridge('continueGoal', cur.id);
      };
      return;
    }

    // All Work Overview
    const cards = (state.overview || []).map((row) =>
      `<button class="drawer-card" style="text-align:left;" data-ovcid="${esc(row.id)}">` +
      `<div style="display:flex;justify-content:space-between;align-items:center;"><strong>${esc(row.title)}</strong>` +
      `<span class="step-badge ${row.state === 'Idle' ? 'ok' : 'run'}">${esc(row.state)}</span></div>` +
      `<div style="font-size:12px;color:var(--ink-secondary);">Jobs: ${row.active_jobs} · Queued: ${row.queued} · ${esc(row.queue_mode)}</div></button>`
    ).join('');
    body.innerHTML = cards || '<div style="color:var(--ink-muted);">No conversations yet.</div>';
    body.querySelectorAll('[data-ovcid]').forEach((el) => {
      el.onclick = () => callBridge('selectConversation', el.dataset.ovcid);
    });
  }

  // --- Dialogs ---
  function promptRename(cid) {
    openModal((card) => {
      card.innerHTML =
        `<div class="modal-head"><h2>Rename conversation</h2><button class="icon-btn" id="mClose">✕</button></div>` +
        `<div class="form-field"><label>Title</label><input id="renameInput" type="text" /></div>` +
        `<div style="display:flex;justify-content:flex-end;gap:8px;"><button class="mini-btn" id="mCancel">Cancel</button><button class="mini-btn primary" id="mSave">Save</button></div>`;
      $('mClose').onclick = $('mCancel').onclick = closeModal;
      $('mSave').onclick = async () => {
        const res = await callBridge('renameConversation', cid, $('renameInput').value);
        if (res.ok) closeModal();
      };
      $('renameInput').focus();
    });
  }

  function openWorktreeModal(cid) {
    openModal((card) => {
      card.innerHTML =
        `<div class="modal-head"><h2>Create Git Worktree</h2><button class="icon-btn" id="mClose">✕</button></div>` +
        `<div class="form-field"><label>New branch name</label><input id="wtBranch" type="text" placeholder="feat/my-branch" /></div>` +
        `<div class="form-field"><label>Base ref (optional)</label><input id="wtBase" type="text" placeholder="HEAD" /></div>` +
        `<div style="display:flex;justify-content:flex-end;gap:8px;"><button class="mini-btn" id="mCancel">Cancel</button><button class="mini-btn primary" id="mCreate">Create</button></div>`;
      $('mClose').onclick = $('mCancel').onclick = closeModal;
      $('mCreate').onclick = async () => {
        const res = await callBridge('createWorktree', cid, $('wtBranch').value, $('wtBase').value);
        if (res.ok) closeModal();
      };
      $('wtBranch').focus();
    });
  }

  function openQueueModal() {
    const q = state.current.queue;
    openModal((card) => {
      const itemsHtml = q.items.map((item) =>
        `<div class="drawer-card"><div style="display:flex;justify-content:space-between;font-size:12px;"><span>${esc(item.state)}</span>` +
        (item.state === 'pending' ? `<button class="mini-btn danger q-cancel" data-qid="${esc(item.id)}">Cancel</button>` : '') +
        `</div><div style="font-size:13px;white-space:pre-wrap;">${esc(item.text || item.filename || '')}</div></div>`
      ).join('');
      card.innerHTML =
        `<div class="modal-head"><h2>Queued Follow-ups</h2><button class="icon-btn" id="mClose">✕</button></div>` +
        (itemsHtml || '<div style="color:var(--ink-muted)">No queued items.</div>');
      $('mClose').onclick = closeModal;
      card.querySelectorAll('.q-cancel').forEach((btn) => {
        btn.onclick = async () => { await callBridge('cancelQueued', state.current.id, btn.dataset.qid); closeModal(); };
      });
    });
  }

  function openLinkAndroidModal() {
    openModal((card) => {
      const projOpts = ['<option value="">No folder (chat only)</option>']
        .concat(state.sidebar.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)} — ${esc(p.root)}</option>`))
        .join('');
      card.innerHTML =
        `<div class="modal-head"><h2>Link Android Side-Chat</h2><button class="icon-btn" id="mClose">✕</button></div>` +
        `<p style="margin:0;color:var(--ink-secondary);font-size:13px;">Paste a side-chat <code>session_id</code> from your Android Muse Agent app, or pull chats Atlas saved on its VM.</p>` +
        `<div class="form-field"><label>Session ID</label><input id="laSid" type="text" placeholder="e.g. 6f1c2d4e-0b7a-4c3e-..." /></div>` +
        `<div class="form-field"><label>Title (optional)</label><input id="laTitle" type="text" placeholder="My Android Chat" /></div>` +
        `<div class="form-field"><label>Attach Workspace (optional)</label><select id="laProj">${projOpts}</select></div>` +
        `<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;">` +
        `<div style="display:flex;gap:8px;"><button class="mini-btn" id="laSyncVm">Sync from VM</button><button class="mini-btn" id="laAskAtlas">Ask Atlas in Main</button></div>` +
        `<button class="mini-btn primary" id="laSubmit">Link &amp; Open</button></div>`;
      $('mClose').onclick = closeModal;
      $('laSyncVm').onclick = async () => { await callBridge('syncRemoteChats'); closeModal(); };
      $('laAskAtlas').onclick = async () => { await callBridge('draftSideChatPrompt'); closeModal(); };
      $('laSubmit').onclick = async () => {
        const res = await callBridge('linkRemoteChat', $('laSid').value, $('laTitle').value, $('laProj').value);
        if (res.ok) closeModal();
      };
      $('laSid').focus();
    });
  }

  function openSettingsModal() {
    openModal((card) => {
      const s = state.settings;
      const comp = s.companion || {};
      const powerItems = [
        ['pair', 'Board Pairing…'],
        ['teach', 'Teach Muse VM Skill…'],
        ['packs', 'Tool Packs…'],
        ['hooks', 'Lifecycle Hooks…'],
        ['mcp', 'Local MCP Servers…'],
        ['vision', 'Auto Visual Feedback…'],
        ['inbox', 'Local Pipe Inbox…'],
        ['edit_checks', 'After-Edit Checks…'],
        ['finish_line', 'Finish-Line Verification…'],
        ['continuity', 'Project Notes…'],
        ['git', 'Git Review…'],
        ['owner_checks', 'Owner Acceptance Checks…'],
      ];
      if (s.hasBusinessPages) powerItems.push(['__business_pages__', 'Business Pages…']);
      const powerBtns = powerItems.map(([k, label]) => `<button class="mini-btn power-dlg-btn" data-kind="${k}">${esc(label)}</button>`).join('');

      const compChecks = [
        ['dodge_cursor', 'Active cursor dodge'],
        ['perch_windows', 'Perch on windows & taskbar'],
        ['follow_monitor', 'Follow active monitor'],
        ['duck_fullscreen', 'Duck fullscreen games/video'],
        ['auto_live_on_voice', 'Auto-Live during voice calls'],
        ['look_here_hotkey', 'Ctrl+Alt+L Look Here hotkey'],
        ['look_here_wiggle', 'Mouse-wiggle Look Here (Live)'],
        ['agency_enabled', 'Allow Atlas self-control (companion.*)'],
        ['ghost_click_through', 'Ghost click-through fade'],
      ].map(([k, label]) =>
        `<label class="settings-check"><input type="checkbox" class="comp-chk" data-key="${k}" ${comp[k] ? 'checked' : ''} /> ${esc(label)}</label>`
      ).join('');

      card.innerHTML =
        `<div class="modal-head"><h2>Settings &amp; Atlas Companion</h2><button class="icon-btn" id="mClose">✕</button></div>` +
        `<div class="drawer-card"><strong>Appearance &amp; Avatar</strong>` +
        `<div style="display:flex;gap:8px;flex-wrap:wrap;">` +
        `<button class="mini-btn" id="stTheme">${state.theme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode'}</button>` +
        `<button class="mini-btn primary" id="stSyncAvatar">Sync Atlas Avatar from VM</button>` +
        `<button class="mini-btn" id="stAskAvatar">Ask Atlas to Publish Avatar</button>` +
        `<button class="mini-btn" id="stTogglePet">${s.companionVisible ? 'Hide Floating Pet' : 'Show Floating Pet'}</button>` +
        `</div></div>` +
        `<div class="drawer-card"><strong>Atlas Companion (Live Desktop Pet)</strong>` +
        `<div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;">` +
        `<div><span style="font-size:12px;color:var(--ink-secondary);margin-right:6px;">Mode</span><span class="seg-row">` +
        ['parked', 'copilot', 'live'].map((m) => `<button class="comp-mode ${comp.mode === m ? 'active' : ''}" data-mode="${m}">${m === 'parked' ? 'Parked' : m === 'copilot' ? 'Co-Pilot' : 'Active Live'}</button>`).join('') +
        `</span></div>` +
        `<div><span style="font-size:12px;color:var(--ink-secondary);margin-right:6px;">Playfulness</span><span class="seg-row">` +
        ['focused', 'cozy', 'playful'].map((p) => `<button class="comp-play ${comp.playfulness === p ? 'active' : ''}" data-play="${p}">${p[0].toUpperCase() + p.slice(1)}</button>`).join('') +
        `</span></div></div>` +
        `<div class="settings-grid">${compChecks}</div>` +
        `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--ink-secondary);">` +
        `<label>Min size (px) <input id="compMinSz" type="number" min="64" max="144" value="${esc(comp.min_size || 80)}" style="width:68px;padding:4px 6px;" /></label>` +
        `<label>Max size (px) <input id="compMaxSz" type="number" min="144" max="280" value="${esc(comp.max_size || 224)}" style="width:68px;padding:4px 6px;" /></label>` +
        `<button class="mini-btn primary" id="stLookHere">Look Here Now</button>` +
        `<button class="mini-btn" id="stPatAtlas">Pat Atlas</button>` +
        `</div></div>` +
        `<div class="drawer-card"><strong>Desktop &amp; Accessibility</strong>` +
        `<label style="display:flex;align-items:center;gap:8px;font-size:13px;"><input id="stOcr" type="checkbox" ${s.windowsOcr ? 'checked' : ''} /> Windows OCR fallback for unreadable windows</label>` +
        `</div>` +
        `<div class="drawer-card"><strong>Power Tools &amp; Configuration</strong>` +
        `<div style="display:flex;gap:8px;flex-wrap:wrap;">${powerBtns}</div></div>`;

      const patchCompanion = (obj) => callBridge('updateCompanionSettings', JSON.stringify(obj));

      $('mClose').onclick = closeModal;
      $('stTheme').onclick = () => { callBridge('setTheme', state.theme === 'dark' ? 'light' : 'dark'); closeModal(); };
      $('stSyncAvatar').onclick = () => { callBridge('syncAtlasAvatar'); closeModal(); };
      $('stAskAvatar').onclick = () => { callBridge('draftAvatarPrompt'); closeModal(); };
      $('stTogglePet').onclick = () => { callBridge('toggleCompanion'); closeModal(); };
      $('stLookHere').onclick = () => { closeModal(); callBridge('triggerLookHere'); };
      $('stPatAtlas').onclick = () => { callBridge('companionHeadPat'); };
      $('stOcr').onchange = (e) => callBridge('setWindowsOcr', e.target.checked);
      card.querySelectorAll('.comp-mode').forEach((btn) => {
        btn.onclick = async () => {
          card.querySelectorAll('.comp-mode').forEach((b) => b.classList.remove('active'));
          btn.classList.add('active');
          await patchCompanion({ mode: btn.dataset.mode });
        };
      });
      card.querySelectorAll('.comp-play').forEach((btn) => {
        btn.onclick = async () => {
          card.querySelectorAll('.comp-play').forEach((b) => b.classList.remove('active'));
          btn.classList.add('active');
          await patchCompanion({ playfulness: btn.dataset.play });
        };
      });
      card.querySelectorAll('.comp-chk').forEach((chk) => {
        chk.onchange = () => patchCompanion({ [chk.dataset.key]: chk.checked });
      });
      $('compMinSz').onchange = () => patchCompanion({ min_size: Number($('compMinSz').value) });
      $('compMaxSz').onchange = () => patchCompanion({ max_size: Number($('compMaxSz').value) });
      card.querySelectorAll('.power-dlg-btn').forEach((btn) => {
        btn.onclick = () => {
          closeModal();
          if (btn.dataset.kind === '__business_pages__') callBridge('openBusinessPages');
          else callBridge('openPowerDialog', btn.dataset.kind);
        };
      });
    });
  }

  function openCommandPalette() {
    openModal((card) => {
      const actions = [
        { label: 'New conversation', detail: 'Current workspace', run: () => callBridge('newConversation', '') },
        { label: 'Toggle Workspace Drawer', detail: 'Diffs, Terminal, Plan (Ctrl+I)', run: () => (drawerOpen ? closeDrawer() : openDrawer()) },
        { label: 'Switch Dark / Light theme', detail: 'Ctrl+Shift+D', run: () => callBridge('setTheme', state.theme === 'dark' ? 'light' : 'dark') },
        { label: 'Phone Remote: Project (Code)', detail: 'Allow Android requests to edit & run', run: () => callBridge('setRemoteMode', true, 'project', state.current.id) },
        { label: 'Phone Remote: Full PC (Desktop)', detail: 'Allow Android requests desktop control', run: () => callBridge('setRemoteMode', true, 'desktop', state.current.id) },
        { label: 'Phone Remote: Off', detail: 'Local requests only', run: () => callBridge('setRemoteMode', false, '', '') },
        { label: 'Link Android side-chat…', detail: 'By session_id or VM manifest', run: openLinkAndroidModal },
        { label: 'Sync Atlas Avatar from VM', detail: 'Pull updated avatar assets', run: () => callBridge('syncAtlasAvatar') },
        { label: 'Look Here Now (Cursor Region)', detail: 'Ctrl+Alt+L · Show Atlas your screen', run: () => callBridge('triggerLookHere') },
        { label: 'Companion Mode: Active Live', detail: 'Full roaming, voice reactivity & wiggle', run: () => callBridge('updateCompanionSettings', JSON.stringify({ mode: 'live' })) },
        { label: 'Companion Mode: Co-Pilot', detail: 'Dodge cursor, perch windows & pips', run: () => callBridge('updateCompanionSettings', JSON.stringify({ mode: 'copilot' })) },
        { label: 'Companion Mode: Parked', detail: 'Static & quiet', run: () => callBridge('updateCompanionSettings', JSON.stringify({ mode: 'parked' })) },
        { label: 'Settings & Power Tools', detail: 'Pairing, MCP, Hooks, Visual Feedback', run: openSettingsModal },
        ...(state.settings.hasBusinessPages ? [{ label: 'Open Business Pages', detail: 'Local CardAssistant panels', run: () => callBridge('openBusinessPages') }] : []),
        { label: `Switch to: ${state.sidebar.main.title}`, detail: 'Shared Main chat', run: () => callBridge('selectConversation', 'main') },
      ];
      for (const proj of state.sidebar.projects) {
        for (const c of proj.chats) actions.push({ label: `Switch to: ${c.title}`, detail: proj.name, run: () => callBridge('selectConversation', c.id) });
      }
      for (const c of state.sidebar.android) {
        actions.push({ label: `Switch to: ${c.title}`, detail: 'Android side-chat', run: () => callBridge('selectConversation', c.id) });
      }

      card.innerHTML =
        `<input id="cpQuery" type="text" placeholder="Type a command or chat name…" style="padding:10px 12px;font-size:14px;" />` +
        `<div id="cpList" style="display:flex;flex-direction:column;gap:3px;max-height:320px;overflow-y:auto;"></div>`;

      const renderList = () => {
        const q = $('cpQuery').value.trim().toLowerCase();
        const filtered = actions.filter((a) => !q || `${a.label} ${a.detail}`.toLowerCase().includes(q)).slice(0, 14);
        $('cpList').innerHTML = filtered.map((a, idx) =>
          `<button class="pop-item cp-item" data-idx="${idx}"><span>${esc(a.label)}</span><span style="color:var(--ink-muted);font-size:12px;">${esc(a.detail)}</span></button>`
        ).join('');
        $('cpList').querySelectorAll('.cp-item').forEach((btn, i) => {
          btn.onclick = () => { closeModal(); filtered[i].run(); };
        });
      };
      $('cpQuery').oninput = renderList;
      $('cpQuery').onkeydown = (e) => {
        if (e.key === 'Enter') {
          const first = $('cpList').querySelector('.cp-item');
          if (first) first.click();
        }
      };
      renderList();
      $('cpQuery').focus();
    });
  }

  // --- Composer Helpers ---
  function autoSizeTextarea() {
    const ta = $('composerInput');
    ta.style.height = 'auto';
    ta.style.height = `${Math.min(180, Math.max(26, ta.scrollHeight))}px`;
  }

  async function updateCompleter() {
    const ta = $('composerInput');
    const popup = $('completerPopup');
    const text = ta.value;
    const pos = ta.selectionStart || 0;

    if (text.startsWith('/') && !text.includes('\n') && pos === text.length) {
      const q = text.toLowerCase();
      completerItems = SLASH_COMMANDS
        .filter((s) => s.cmd.includes(q) || s.desc.toLowerCase().includes(q.slice(1)))
        .map((s) => ({ label: s.cmd, desc: s.desc, insert: s.cmd }));
      completerRange = [0, text.length];
    } else {
      const prefix = text.slice(0, pos);
      const at = prefix.lastIndexOf('@');
      if (at >= 0 && (at === 0 || /\s/.test(prefix[at - 1])) && !/\s/.test(prefix.slice(at + 1))) {
        const res = await callBridge('listWorkspaceFiles', state.current.id, prefix.slice(at + 1));
        completerItems = (res.files || []).map((f) => ({ label: `@${f}`, desc: 'file', insert: `@${f} ` }));
        completerRange = [at, pos];
      } else {
        completerItems = [];
      }
    }

    if (!completerItems.length) {
      popup.classList.add('hidden');
      return;
    }
    completerIndex = 0;
    popup.innerHTML = completerItems.map((it, i) =>
      `<button class="completer-item ${i === 0 ? 'selected' : ''}" data-cidx="${i}"><span>${esc(it.label)}</span><span class="completer-desc">${esc(it.desc)}</span></button>`
    ).join('');
    popup.classList.remove('hidden');
    popup.querySelectorAll('.completer-item').forEach((el) => {
      el.onclick = () => applyCompleterItem(Number(el.dataset.cidx));
    });
  }

  function applyCompleterItem(idx) {
    const item = completerItems[idx];
    if (!item || !completerRange) return;
    const ta = $('composerInput');
    const [start, end] = completerRange;
    ta.value = ta.value.slice(0, start) + item.insert + ta.value.slice(end);
    ta.selectionStart = ta.selectionEnd = start + item.insert.length;
    $('completerPopup').classList.add('hidden');
    completerItems = [];
    autoSizeTextarea();
    ta.focus();
  }

  async function handleSend() {
    const ta = $('composerInput');
    const text = ta.value;
    const trimmed = text.trim();

    if (trimmed.startsWith('/') && !trimmed.includes('\n')) {
      const lower = trimmed.toLowerCase();
      let handled = true;
      if (lower === '/remote off') await callBridge('setRemoteMode', false, '', '');
      else if (lower === '/remote project') await callBridge('setRemoteMode', true, 'project', state.current.id);
      else if (lower === '/remote desktop') await callBridge('setRemoteMode', true, 'desktop', state.current.id);
      else if (lower === '/voice') $('btnVoice').click();
      else if (lower === '/theme dark') await callBridge('setTheme', 'dark');
      else if (lower === '/theme light') await callBridge('setTheme', 'light');
      else if (lower === '/drawer' || lower === '/inspector') drawerOpen ? closeDrawer() : openDrawer();
      else if (lower === '/link-chat') openLinkAndroidModal();
      else if (lower === '/sync-chats') await callBridge('syncRemoteChats');
      else if (lower === '/sync-avatar') await callBridge('syncAtlasAvatar');
      else if (lower === '/look') await callBridge('triggerLookHere');
      else if (lower === '/companion parked') await callBridge('updateCompanionSettings', JSON.stringify({ mode: 'parked' }));
      else if (lower === '/companion copilot') await callBridge('updateCompanionSettings', JSON.stringify({ mode: 'copilot' }));
      else if (lower === '/companion live') await callBridge('updateCompanionSettings', JSON.stringify({ mode: 'live' }));
      else if (lower === '/stop' || lower === '/resume') await callBridge('toggleWork');
      else handled = false;
      if (handled) {
        ta.value = '';
        autoSizeTextarea();
        $('completerPopup').classList.add('hidden');
        await callBridge('saveDraft', state.current.id, '');
        return;
      }
    }

    const res = await callBridge('sendMessage', state.current.id, text);
    if (res.ok) {
      ta.value = '';
      autoSizeTextarea();
    }
  }

  // --- Static Wire-up ---
  function bindEvents() {
    $('btnToggleSidebar').onclick = () => $('sidebar').classList.toggle('collapsed');
    $('btnNewChat').onclick = () => callBridge('newConversation', '');
    $('btnCmdPalette').onclick = openCommandPalette;
    $('btnThemeToggle').onclick = () => callBridge('setTheme', state.theme === 'dark' ? 'light' : 'dark');
    $('btnPetToggle').onclick = () => callBridge('toggleCompanion');
    $('btnOpenSettings').onclick = openSettingsModal;
    $('btnStopWork').onclick = () => callBridge('toggleWork');
    $('btnToggleDrawer').onclick = () => (drawerOpen ? closeDrawer() : openDrawer());
    $('btnCloseDrawer').onclick = closeDrawer;
    $('sidebarSearch').oninput = () => renderSidebar();

    document.querySelectorAll('.drawer-tab').forEach((btn) => {
      btn.onclick = () => openDrawer(btn.dataset.tab);
    });

    document.querySelectorAll('#modeSegmented button').forEach((btn) => {
      btn.onclick = () => callBridge('setMode', state.current.id, btn.dataset.mode);
    });

    $('btnChatTitle').onclick = () => {
      if (!state.current.isMain) promptRename(state.current.id);
    };

    $('btnFolderPill').onclick = () => {
      const cur = state.current;
      showPopover($('btnFolderPill'), (pop) => {
        const items = [];
        if (cur.project) {
          items.push(`<div class="pop-label">${esc(cur.project.root)}</div>`);
          items.push(`<button class="pop-item" id="fpOpen">Open folder in Explorer</button>`);
          items.push(`<button class="pop-item" id="fpCopy">Copy folder path</button>`);
          items.push(`<button class="pop-item" id="fpWorktree">Create isolated Git worktree…</button>`);
          items.push('<div class="pop-sep"></div>');
        }
        items.push(`<button class="pop-item" id="fpNewFolder">Attach a folder from PC…</button>`);
        for (const p of state.sidebar.projects) {
          items.push(`<button class="pop-item fp-proj" data-pid="${esc(p.id)}">Use ${esc(p.name)}</button>`);
        }
        pop.innerHTML = items.join('');
        if ($('fpOpen')) $('fpOpen').onclick = () => { closePopover(); callBridge('openFolder', cur.project.root); };
        if ($('fpCopy')) $('fpCopy').onclick = () => { closePopover(); callBridge('copyText', cur.project.root); };
        if ($('fpWorktree')) $('fpWorktree').onclick = () => { closePopover(); openWorktreeModal(cur.id); };
        $('fpNewFolder').onclick = () => { closePopover(); callBridge('createWorkspaceFromFolder', cur.id); };
        pop.querySelectorAll('.fp-proj').forEach((b) => {
          b.onclick = () => { closePopover(); callBridge('attachWorkspace', cur.id, b.dataset.pid); };
        });
      });
    };

    $('btnPhoneAccess').onclick = () => {
      const rm = state.remoteMode;
      showPopover($('btnPhoneAccess'), (pop) => {
        const chats = [state.sidebar.main, ...state.sidebar.android].concat(...state.sidebar.projects.map((p) => p.chats));
        const opts = chats.map((c) => `<option value="${esc(c.id)}" ${c.id === rm.conversation_id ? 'selected' : ''}>${esc(c.title)}</option>`).join('');
        pop.innerHTML =
          `<div class="pop-label">Android / Web Remote Access</div>` +
          `<button class="pop-item" id="rmOff"><span>Off (local only)</span><span>${!rm.enabled ? '✓' : ''}</span></button>` +
          `<button class="pop-item" id="rmRead"><span>Ask (Read only)</span><span>${rm.enabled && rm.profile === 'read_only' ? '✓' : ''}</span></button>` +
          `<button class="pop-item" id="rmCode"><span>Code (Files &amp; Shell)</span><span>${rm.enabled && rm.profile === 'project' ? '✓' : ''}</span></button>` +
          `<button class="pop-item" id="rmDesk"><span>Full PC (Desktop control)</span><span>${rm.enabled && rm.profile === 'desktop' ? '✓' : ''}</span></button>` +
          `<div class="pop-sep"></div>` +
          `<div class="pop-label">Target Workspace Chat</div>` +
          `<div style="padding:4px 8px;"><select id="rmTarget" style="width:100%;padding:5px 8px;">${opts}</select></div>` +
          (rm.needsDesktopReconnect ? `<button class="pop-item" style="color:var(--amber)" id="rmRecon">↻ Reconnect to register Desktop tools</button>` : '');
        $('rmOff').onclick = () => { closePopover(); callBridge('setRemoteMode', false, '', ''); };
        $('rmRead').onclick = () => { closePopover(); callBridge('setRemoteMode', true, 'read_only', $('rmTarget').value); };
        $('rmCode').onclick = () => { closePopover(); callBridge('setRemoteMode', true, 'project', $('rmTarget').value); };
        $('rmDesk').onclick = () => { closePopover(); callBridge('setRemoteMode', true, 'desktop', $('rmTarget').value); };
        $('rmTarget').onchange = () => callBridge('setRemoteMode', rm.enabled, rm.profile, $('rmTarget').value);
        if ($('rmRecon')) $('rmRecon').onclick = () => { closePopover(); callBridge('reconnectMuse'); };
      });
    };

    $('btnConnPill').onclick = () => {
      showPopover($('btnConnPill'), (pop) => {
        pop.innerHTML =
          `<div class="pop-label">${esc(state.connection.detail)}</div>` +
          `<button class="pop-item" id="cpConn">Connect</button>` +
          `<button class="pop-item" id="cpRecon">Reconnect</button>` +
          `<button class="pop-item" id="cpDisc">Disconnect</button>` +
          `<div class="pop-sep"></div>` +
          `<button class="pop-item" id="cpPair">Pair ESP32 board…</button>`;
        $('cpConn').onclick = () => { closePopover(); callBridge('connectMuse'); };
        $('cpRecon').onclick = () => { closePopover(); callBridge('reconnectMuse'); };
        $('cpDisc').onclick = () => { closePopover(); callBridge('disconnectMuse'); };
        $('cpPair').onclick = () => { closePopover(); callBridge('openPowerDialog', 'pair'); };
      });
    };

    $('btnVoice').onclick = () => {
      if (state.voice.active) callBridge('endVoice');
      else callBridge('startVoice', state.current.id);
    };
    $('btnVoiceMute').onclick = () => callBridge('toggleVoiceMute');
    $('btnVoiceInterrupt').onclick = () => callBridge('interruptVoice');
    $('btnVoiceHangup').onclick = () => callBridge('endVoice');

    $('btnAttachMenu').onclick = () => {
      showPopover($('btnAttachMenu'), (pop) => {
        pop.innerHTML =
          `<button class="pop-item" id="atImg">Attach image…</button>` +
          `<button class="pop-item" id="atDoc">Attach file or document…</button>`;
        $('atImg').onclick = () => { closePopover(); callBridge('pickImage', state.current.id); };
        $('atDoc').onclick = () => { closePopover(); callBridge('pickDocument', state.current.id); };
      });
    };

    $('btnSend').onclick = handleSend;
    $('btnQueue').onclick = async () => {
      const ta = $('composerInput');
      const res = await callBridge('queueMessage', state.current.id, ta.value);
      if (res.ok) { ta.value = ''; autoSizeTextarea(); }
    };

    const ta = $('composerInput');
    ta.oninput = () => {
      autoSizeTextarea();
      updateCompleter();
      clearTimeout(draftTimer);
      draftTimer = setTimeout(() => {
        if (state) callBridge('saveDraft', state.current.id, ta.value);
      }, 220);
    };
    ta.onkeydown = (e) => {
      const popup = $('completerPopup');
      if (!popup.classList.contains('hidden')) {
        if (e.key === 'Escape') { popup.classList.add('hidden'); e.preventDefault(); return; }
        if (e.key === 'ArrowDown') {
          completerIndex = (completerIndex + 1) % completerItems.length;
          popup.querySelectorAll('.completer-item').forEach((el, i) => el.classList.toggle('selected', i === completerIndex));
          e.preventDefault(); return;
        }
        if (e.key === 'ArrowUp') {
          completerIndex = (completerIndex - 1 + completerItems.length) % completerItems.length;
          popup.querySelectorAll('.completer-item').forEach((el, i) => el.classList.toggle('selected', i === completerIndex));
          e.preventDefault(); return;
        }
        if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
          applyCompleterItem(completerIndex);
          e.preventDefault(); return;
        }
      }
      if (e.key === 'Enter' && e.ctrlKey && e.shiftKey) {
        $('btnQueue').click(); e.preventDefault(); return;
      }
      if (e.key === 'Enter' && !e.shiftKey && !e.altKey && !e.metaKey) {
        handleSend(); e.preventDefault();
      }
    };
    ta.addEventListener('paste', (e) => {
      const items = e.clipboardData && e.clipboardData.items;
      if (!items) return;
      for (const item of items) {
        if (item.type.startsWith('image/')) {
          const file = item.getAsFile();
          if (!file) continue;
          const reader = new FileReader();
          reader.onload = () => callBridge('pasteImageDataUrl', state.current.id, reader.result, file.name || 'clipboard.png');
          reader.readAsDataURL(file);
          e.preventDefault();
          return;
        }
      }
    });

    // Global click-outside & keyboard shortcuts
    document.addEventListener('click', (e) => {
      if (!$('popover').classList.contains('hidden') && !e.target.closest('#popover') && !e.target.closest('button')) {
        closePopover();
      }
    });
    $('modalBackdrop').addEventListener('click', (e) => {
      if (e.target === $('modalBackdrop')) closeModal();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { closePopover(); closeModal(); $('completerPopup').classList.add('hidden'); }
      if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'p') { e.preventDefault(); openCommandPalette(); }
      if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'k') { e.preventDefault(); $('sidebarSearch').focus(); }
      if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'b') { e.preventDefault(); $('sidebar').classList.toggle('collapsed'); }
      if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'i') { e.preventDefault(); drawerOpen ? closeDrawer() : openDrawer(); }
      if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 'd') { e.preventDefault(); callBridge('setTheme', state.theme === 'dark' ? 'light' : 'dark'); }
      if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'n') { e.preventDefault(); callBridge('newConversation', ''); }
    });
  }

  // --- Bootstrap QWebChannel ---
  function init() {
    bindEvents();
    if (typeof QWebChannel === 'undefined' || !window.qt || !window.qt.webChannelTransport) {
      toast('Waiting for Qt bridge…', 'error');
      return;
    }
    new QWebChannel(window.qt.webChannelTransport, (channel) => {
      bridge = channel.objects.bridge;
      bridge.stateChanged.connect((jsonStr) => {
        try {
          state = JSON.parse(jsonStr);
          renderAll();
        } catch {}
      });
      bridge.toast.connect((jsonStr) => {
        try {
          const t = JSON.parse(jsonStr);
          toast(t.text, t.kind || 'info');
        } catch {}
      });
      bridge.getState((raw) => {
        try {
          state = JSON.parse(raw);
          renderAll();
        } catch {}
      });
    });
  }

  document.addEventListener('DOMContentLoaded', init);
})();
