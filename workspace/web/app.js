/* Oxygen web agent front-end (vanilla JS, no external dependencies) */
const state = {
  mode: 'auto',
  models: [],
  current: null,
  history: [],
  busy: false,
  ready: false,
  error: '',
  llmPort: '',
  context: 0,
  workRoot: '',
  workPath: '',
  workParent: '',
  workProject: true,
  workEntries: [],
  editorPath: '',
  editorExists: false,
  editorDirty: false,
};

const $ = (s) => document.querySelector(s);
const els = {
  newChat: $('#newChat'),
  clearMem: $('#clearMem'),
  workToggle: $('#workToggle'),
  modelList: $('#modelList'),
  statusDot: $('#statusDot'),
  statusText: $('#statusText'),
  modeTitle: $('#modeTitle'),
  modeSub: $('#modeSub'),
  modelBadge: $('#modelBadge'),
  ctxBadge: $('#ctxBadge'),
  chat: $('#chat'),
  welcome: $('#welcome'),
  welcomeText: $('#welcomeText'),
  suggestions: $('#suggestions'),
  messages: $('#messages'),
  composer: $('#composer'),
  input: $('#input'),
  sendBtn: $('#sendBtn'),
  busyHint: $('#busyHint'),
  toast: $('#toast'),
  workPanel: $('#workPanel'),
  composerWrap: $('#composerWrap'),
  workRoot: $('#workRoot'),
  workPath: $('#workPath'),
  workList: $('#workList'),
  workChangeRoot: $('#workChangeRoot'),
  workRefresh: $('#workRefresh'),
  workNewFile: $('#workNewFile'),
  workNewDir: $('#workNewDir'),
  workHint: $('#workHint'),
  editorName: $('#editorName'),
  editor: $('#editor'),
  editorSave: $('#editorSave'),
  editorDownload: $('#editorDownload'),
  editorStatus: $('#editorStatus'),
};

const COPY_ICON = '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
const CHECK_ICON = '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg>';
const CODE_LANG_LABELS = {
  cpp: 'C++', c: 'C', py: 'Python', python: 'Python', js: 'JavaScript', javascript: 'JavaScript',
  ts: 'TypeScript', typescript: 'TypeScript', html: 'HTML', css: 'CSS', json: 'JSON',
  java: 'Java', go: 'Go', golang: 'Go', rust: 'Rust', rs: 'Rust', sql: 'SQL',
  bash: 'Shell', sh: 'Shell', shell: 'Shell', md: 'Markdown', markdown: 'Markdown',
  yaml: 'YAML', yml: 'YAML', xml: 'XML', php: 'PHP', kt: 'Kotlin', swift: 'Swift',
};

function esc(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function codeBlockHTML(b) {
  const lang = (b && b.lang) || '';
  const label = CODE_LANG_LABELS[lang] || (lang ? lang.toUpperCase() : '代码');
  const caret = b && b.live ? '<span class="stream-caret"></span>' : '';
  return '<div class="code-block' + (b && b.live ? ' live' : '') + '">' +
    '<div class="code-head"><span class="code-lang">' + esc(label) + '</span>' +
    '<button type="button" class="code-copy ripple" aria-label="复制代码" title="复制代码">' + COPY_ICON + '</button></div>' +
    '<pre><code>' + esc((b && b.code || '').replace(/\n$/, '')) + caret + '</code></pre></div>';
}

function renderMarkdown(src, opts) {
  const live = !!(opts && opts.liveFence);
  src = String(src || '').replace(/\r\n/g, '\n');
  const blocks = [];
  // Closed fenced blocks. Requires a newline after the opening fence so inline
  // triple backticks in prose are not treated as code.
  src = src.replace(/```([a-zA-Z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```/g, (m, lang, code) => {
    blocks.push({ lang: lang.toLowerCase(), code });
    return '\u0001' + (blocks.length - 1) + '\u0002';
  });
  // Unterminated fence: while the model is still streaming, render the partial
  // code with the same styled block so layout does not jump at completion.
  const fenceStart = src.lastIndexOf('```');
  if (fenceStart >= 0) {
    const after = src.slice(fenceStart + 3);
    const m = after.match(/^([a-zA-Z0-9_+-]*)[ \t]*\r?\n?([\s\S]*)$/);
    if (m && !/```/.test(after)) {
      blocks.push({ lang: m[1].toLowerCase(), code: m[2], live });
      src = src.slice(0, fenceStart) + '\u0001' + (blocks.length - 1) + '\u0002';
    }
  }
  src = esc(src);
  const inlines = [];
  src = src.replace(/`([^`\n]+)`/g, (m, code) => {
    inlines.push(code);
    return '\u0003' + (inlines.length - 1) + '\u0004';
  });
  src = src.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  src = src.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const lines = src.split('\n');
  let html = '', inP = false, list = null;
  const closeP = () => { if (inP) { html += '</p>'; inP = false; } };
  const closeList = () => { if (list) { html += '</' + list + '>'; list = null; } };
  for (const raw of lines) {
    if (raw.trim() === '') { closeP(); closeList(); continue; }
    if (/^\u0001\d+\u0002$/.test(raw.trim())) { closeP(); closeList(); html += raw.trim(); continue; }
    let m = raw.match(/^(#{1,4})\s+(.*)$/);
    if (m) {
      closeP(); closeList();
      const lvl = Math.min(4, m[1].length + 1);
      html += `<h${lvl}>${m[2]}</h${lvl}>`;
      continue;
    }
    m = raw.match(/^\s*[-*•]\s+(.*)$/);
    if (m) {
      closeP();
      if (list !== 'ul') { closeList(); html += '<ul>'; list = 'ul'; }
      html += `<li>${m[1]}</li>`;
      continue;
    }
    m = raw.match(/^\s*\d+[.、)]\s+(.*)$/);
    if (m) {
      closeP();
      if (list !== 'ol') { closeList(); html += '<ol>'; list = 'ol'; }
      html += `<li>${m[1]}</li>`;
      continue;
    }
    closeList();
    if (!inP) { html += '<p>'; inP = true; } else { html += '<br>'; }
    html += raw;
  }
  closeP(); closeList();
  html = html.replace(/\u0003(\d+)\u0004/g, (m, i) => '<code>' + inlines[i] + '</code>');
  html = html.replace(/\u0001(\d+)\u0002/g, (m, i) => codeBlockHTML(blocks[Number(i)]));
  return html;
}

function fmtSize(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1024 / 1024).toFixed(2) + ' MB';
}

let toastTimer = null;
function toast(text, ms = 2800) {
  els.toast.textContent = text;
  els.toast.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => els.toast.classList.remove('show'), ms);
}

async function getJSON(url) {
  const r = await fetch(url, { cache: 'no-store' });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

function setStatus(kind, text) {
  els.statusDot.className = 'dot ' + kind;
  els.statusText.textContent = text;
}

function suggestItems() {
  return [
    { tag: '办公', title: '季度工作总结', sub: '自动生成可下载 Word 文档',
      prompt: '请帮我做一份市场部2026年第四季度工作总结 Word 文档，包含工作概述、主要成果、存在问题和下季度计划。' },
    { tag: '联网', title: 'Layui 最新 CDN 引入', sub: '自动搜索并整理参考来源',
      prompt: 'Layui 最新版 CDN 怎么引入？请给出官方地址和示例。' },
    { tag: '网页', title: '贪吃蛇小游戏', sub: '生成可直接运行的 HTML 文件',
      prompt: '写一个简单的贪吃蛇游戏（html）' },
    { tag: '编程', title: 'Python 单词统计', sub: '自动给出思路与完整代码',
      prompt: '用 Python 写一个函数，统计字符串中每个单词出现的次数并按次数排序。' },
  ];
}
function renderSuggestions() {
  const items = suggestItems();
  els.suggestions.innerHTML = items.map((s, i) =>
    `<button class="suggestion ripple" type="button" data-i="${i}" style="--i:${i}" aria-label="${esc(s.title)}：${esc(s.sub)}">
      <span class="s-tag">${esc(s.tag)}</span>
      <span class="s-title">${esc(s.title)}</span>
      <span class="s-sub">${esc(s.sub)}</span>
    </button>`).join('');
  els.suggestions.querySelectorAll('.suggestion').forEach((btn) => {
    btn.addEventListener('click', () => {
      const s = items[Number(btn.dataset.i)];
      if (state.busy) { toast('正在生成中，请稍候'); return; }
      els.input.value = s.prompt;
      autoSize();
      sendMessage();
    });
  });
}

function replayAnimation(el) {
  if (!el) return;
  el.style.animation = 'none';
  void el.offsetWidth;
  el.style.animation = '';
}

function updateHeader() {
  if (state.mode === 'work') {
    els.modeTitle.textContent = '本地文件';
    els.modeSub.textContent = '查看、编辑和保存本地工作目录中的文本文件';
    return;
  }
  els.modeTitle.textContent = 'Oxygen 智能助手';
  els.modeSub.textContent = '办公、联网搜索、编程与知识问答，一句话完成';
  els.input.placeholder = '描述你想完成的任务，例如：做一个贪吃蛇游戏或季度工作总结...';
  els.welcomeText.textContent = '写文档、做表格、生成网页或游戏、联网查资料、看懂图片文字或语音提问，直接说需求就好。';
}

function setMode(mode) {
  state.mode = mode === 'work' ? 'work' : 'auto';
  const isWork = state.mode === 'work';
  if (els.workToggle) {
    els.workToggle.classList.toggle('active', isWork);
    els.workToggle.setAttribute('aria-pressed', isWork ? 'true' : 'false');
  }
  els.workPanel.classList.toggle('hidden', !isWork);
  els.chat.classList.toggle('hidden', isWork);
  els.composerWrap.classList.toggle('hidden', isWork);
  updateHeader();
  if (isWork) {
    replayAnimation(els.workPanel);
    loadWork();
  } else {
    replayAnimation(els.chat);
    replayAnimation(els.welcome);
    renderSuggestions();
  }
}

function renderModels() {
  if (!state.models.length) {
    els.modelList.innerHTML = '<div class="loading-line">没有可用模型</div>';
    return;
  }
  els.modelList.innerHTML = state.models.map((m) => `
    <button class="model-item ripple ${m.active ? 'active' : ''}" type="button" data-key="${esc(m.key)}" aria-pressed="${m.active ? 'true' : 'false'}">
      <span class="m-top">
        <span class="m-name" title="${esc(m.name)}">${esc(m.name)}</span>
        ${m.active ? '<span class="m-check" aria-label="当前模型">✓</span>' : ''}
      </span>
      <span class="m-meta">
        <span class="m-badge">${esc(m.badge || '模型')}</span>
        <span class="m-desc" title="${esc(m.desc || '')}">${esc(m.desc || '')}</span>
      </span>
    </button>`).join('');
  els.modelList.querySelectorAll('.model-item').forEach((btn) => {
    btn.addEventListener('click', () => selectModel(btn.dataset.key));
  });
}

function applyState(st) {
  if (!st) return;
  state.models = st.models || [];
  state.current = st.current;
  state.ready = !!st.ready;
  state.error = st.error || '';
  state.llmPort = st.llm_port || '';
  state.context = st.context || 0;
  state.workRoot = st.work_root || '';
  state.workProject = st.work_project !== false;
  if (els.workRoot) els.workRoot.value = state.workRoot;
  if (els.workHint && st.work_project === false) {
    els.workHint.textContent = '当前目录在项目外: 可以读取和列目录; 写入或覆盖需要确认, 覆盖前自动生成 .bak 备份. 不提供删除.';
  }
  renderModels();
  els.modelBadge.textContent = st.current_name || '--';
  els.ctxBadge.textContent = '上下文 ' + (st.context || '--');
  if (state.busy) return;
  if (state.ready) setStatus('ok', '模型已就绪 · 端口 ' + (st.llm_port || '?'));
  else if (state.error) setStatus('err', '模型启动失败');
  else setStatus('', '模型加载中...');
}

async function refreshState() {
  try {
    const st = await getJSON('/api/state');
    applyState(st);
    return st;
  } catch (e) {
    setStatus('err', '无法连接本地服务');
    return null;
  }
}

async function selectModel(key) {
  if (state.busy) { toast('正在生成回复，请稍后再切换模型'); return; }
  if (!key || key === state.current) return;
  const target = state.models.find((m) => m.key === key);
  setBusyUI(true, '正在切换模型...');
  setStatus('busy', '正在切换模型...');
  try {
    const r = await fetch('/api/model', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key }),
    });
    const data = await r.json();
    if (!r.ok || !data.ok) {
      applyState(data.state);
      throw new Error(data.error || '切换失败');
    }
    applyState(data.state);
    toast('已切换模型：' + (target ? target.name : key));
  } catch (e) {
    toast('模型切换失败：' + e.message, 4200);
    await refreshState();
  } finally {
    setBusyUI(false);
  }
}

function setBusyUI(busy, hint) {
  state.busy = busy;
  els.sendBtn.disabled = busy;
  els.newChat.disabled = busy;
  els.clearMem.disabled = busy;
  els.busyHint.textContent = busy ? (hint || '生成中...') : '';
  if (busy) setStatus('busy', hint || '生成中...');
  else if (state.ready) setStatus('ok', '模型已就绪 · 端口 ' + (state.llmPort || '?'));
}

function fileCardsHTML(files) {
  if (!Array.isArray(files) || !files.length) return '';
  const labels = { docx: 'DOCX', pptx: 'PPTX', xlsx: 'XLSX', md: 'MD', html: 'HTML', zip: 'ZIP',
    py: 'PY', js: 'JS', ts: 'TS', css: 'CSS', json: 'JSON', sql: 'SQL', sh: 'SH', txt: 'TXT',
    c: 'C', cpp: 'C++', java: 'JAVA', go: 'GO', rs: 'RS', yaml: 'YAML', xml: 'XML' };
  return '<div class="file-cards">' + files.map((f) => {
    const typ = ['docx', 'pptx', 'xlsx', 'md', 'html', 'zip'].includes(f.type) ? f.type : 'code';
    const ext = String(f.name || '').split('.').pop().toLowerCase();
    const label = labels[f.type] || labels[ext] || (ext ? ext.toUpperCase().slice(0, 4) : 'FILE');
    const sub = (f.title ? f.title + ' · ' : '') + fmtSize(f.size);
    return `<a class="file-card ripple" href="${esc(f.url)}" download="${esc(f.name)}" target="_blank" rel="noopener">
      <span class="file-icon ${typ}">${label}</span>
      <span class="file-info"><span class="file-name">${esc(f.name)}</span><span class="file-sub">${esc(sub)}</span></span>
      <span class="file-dl">下载</span>
    </a>`;
  }).join('') + '</div>';
}

function sourcesHTML(sources) {
  if (!Array.isArray(sources) || !sources.length) return '';
  const items = sources.map((s, i) => {
    let host = '';
    try { host = new URL(s.url).hostname.replace(/^www\./, ''); } catch (e) { host = s.url || ''; }
    return `<a class="source-card ripple" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">
      <span class="source-num">${i + 1}</span>
      <span class="source-body">
        <span class="source-title">${esc(s.title || host || '来源')}</span>
        <span class="source-url">${esc(host)}</span>
      </span>
    </a>`;
  }).join('');
  return `<div class="sources"><div class="sources-title">参考来源 · ${sources.length}</div>${items}</div>`;
}

function makeAvatar(role) {
  const d = document.createElement('div');
  d.className = 'avatar';
  d.textContent = role === 'user' ? '你' : 'O';
  return d;
}

function appendStaticMessage(msg) {
  const wrap = document.createElement('div');
  wrap.className = 'msg ' + (msg.role === 'user' ? 'user' : 'assistant');
  wrap.appendChild(makeAvatar(msg.role));
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  if (msg.role === 'user') {
    if (msg.attachments && msg.attachments.length) bubble.insertAdjacentHTML('beforeend', attachmentsHTML(msg.attachments));
    const userText = document.createElement('div');
    userText.className = 'user-text';
    userText.textContent = msg.content;
    bubble.appendChild(userText);
  }
  else bubble.innerHTML = renderMarkdown(msg.content);
  if (msg.role === 'assistant' && msg.files && msg.files.length) {
    bubble.insertAdjacentHTML('beforeend', fileCardsHTML(msg.files));
  }
  if (msg.role === 'assistant' && msg.sources && msg.sources.length) {
    bubble.insertAdjacentHTML('beforeend', sourcesHTML(msg.sources));
  }
  if (msg.role === 'assistant' && msg.kind === 'error') bubble.classList.add('error-text');
  if (msg.role === 'assistant' && msg.content) addAssistantTools(bubble, msg.content);
  wrap.appendChild(bubble);
  els.messages.appendChild(wrap);
  return bubble;
}

function renderHistory() {
  els.messages.innerHTML = '';
  if (!state.history.length) {
    els.welcome.style.display = '';
    els.welcomeText && updateHeader();
    renderSuggestions();
    return;
  }
  els.welcome.style.display = 'none';
  for (const m of state.history) appendStaticMessage(m);
  scrollBottom();
}

function scrollBottom(force) {
  if (force !== false) els.chat.scrollTop = els.chat.scrollHeight;
}

let scrollTick = null;
function scheduleScroll() {
  if (scrollTick) return;
  scrollTick = requestAnimationFrame(() => { scrollTick = null; scrollBottom(); });
}

async function copyCodeText(text, btn) {
  let ok = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      ok = true;
    }
  } catch (e) { ok = false; }
  if (!ok) {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      ok = document.execCommand('copy');
      ta.remove();
    } catch (e) { ok = false; }
  }
  if (btn && ok) {
    btn.classList.add('copied');
    btn.innerHTML = CHECK_ICON;
    setTimeout(() => { btn.classList.remove('copied'); btn.innerHTML = COPY_ICON; }, 1500);
  }
  toast(ok ? '代码已复制' : '复制失败，请手动选择复制');
}

function createAssistantStream() {
  els.welcome.style.display = 'none';
  const wrap = document.createElement('div');
  wrap.className = 'msg assistant';
  wrap.appendChild(makeAvatar('assistant'));
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  bubble.innerHTML = '<span class="typing"><i></i><i></i><i></i></span> <span class="busy-text">正在思考...</span>';
  wrap.appendChild(bubble);
  els.messages.appendChild(wrap);
  scrollBottom();
  return { wrap, bubble };
}

function setBubbleStatus(bubble, text) {
  bubble.innerHTML = '<span class="typing"><i></i><i></i><i></i></span> <span class="busy-text">' + esc(text) + '</span>';
}

function parseSSEBlock(block) {
  let event = 'message', dataLines = [];
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return null;
  try { return { event, data: JSON.parse(dataLines.join('\n')) }; } catch (e) { return null; }
}

async function streamChat(body, onEvent) {
  const resp = await fetch('/api/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  if (!resp.ok) {
    let msg = 'HTTP ' + resp.status;
    try { const j = await resp.json(); msg = j.error || msg; } catch (e) {}
    throw new Error(msg);
  }
  if (!resp.body) throw new Error('浏览器不支持流式响应');
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buf = '';
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const block = buf.slice(0, idx).replace(/\r/g, '');
      buf = buf.slice(idx + 2);
      const parsed = parseSSEBlock(block);
      if (parsed) onEvent(parsed.event, parsed.data);
    }
  }
  if (buf.trim()) {
    const parsed = parseSSEBlock(buf.replace(/\r/g, ''));
    if (parsed) onEvent(parsed.event, parsed.data);
  }
}

async function refreshHistoryQuiet() {
  try {
    const data = await getJSON('/api/history');
    state.history = data.messages || [];
    if (!state.history.length) {
      // all failed turns were removed server-side; keep existing DOM but hide welcome state correctly
    }
  } catch (e) {}
}

async function sendMessage() {
  if (state.busy) return;
  const text = els.input.value.trim();
  if (state.pendingUploads > 0 || state.attachments.some(a => a.status === 'analyzing')) {
    toast('图片正在识别中，请稍候...');
    return;
  }
  const readyAtts = (state.attachments || []).filter(a => a.status === 'ready' && a.meta).map(a => a.meta);
  if (!text && !readyAtts.length) return;
  if (!state.ready) { toast('模型尚未就绪：' + (state.error || '请稍候')); return; }
  // Unified C-end assistant: let the backend route to office/search/code/knowledge.
  const mode = 'auto';
  const wireText = text || '请识别并说明图片内容。';

  // append user message to DOM
  els.welcome.style.display = 'none';
  appendStaticMessage({ role: 'user', content: wireText, attachments: readyAtts });
  els.input.value = '';
  clearAttachments();
  autoSize();
  const stream = createAssistantStream();

  setBusyUI(true, '正在理解需求...');
  let acc = '';
  let gotDelta = false;
  let finalEvent = null;
  let errorMsg = '';
  let lastProgress = 0;
  // Re-rendering the whole bubble on every delta replays CSS animations and
  // causes visible jitter; paint at most once per animation frame instead.
  let renderQueued = false;
  let finalized = false;
  const paintStream = () => {
    stream.bubble.innerHTML = renderMarkdown(acc, { liveFence: true });
    scheduleScroll();
  };
  const throttledPaint = () => {
    if (renderQueued || finalized) return;
    renderQueued = true;
    requestAnimationFrame(() => {
      renderQueued = false;
      if (finalized) return;
      paintStream();
    });
  };

  const handleEvent = (event, data) => {
    if (event === 'meta') {
      if (!gotDelta) {
        const actual = data && data.mode;
        if (actual === 'office') setBubbleStatus(stream.bubble, '正在理解需求并准备文件...');
        else if (actual === 'search') setBubbleStatus(stream.bubble, '正在联网搜索...');
        else if (actual === 'code') setBubbleStatus(stream.bubble, '正在编写并校验代码...');
      }
    } else if (event === 'replace') {
      const full = (data && data.text) || '';
      if (full) {
        if (!gotDelta) { gotDelta = true; stream.bubble.classList.remove('loading'); stream.bubble.classList.add('streaming'); }
        acc = full;
        throttledPaint();
      }
    } else if (event === 'status') {
      if (!gotDelta && data && data.text) setBubbleStatus(stream.bubble, data.text);
    } else if (event === 'progress') {
      if (!gotDelta && data && data.chars) {
        const now = Date.now();
        if (now - lastProgress > 120) {
          lastProgress = now;
          setBubbleStatus(stream.bubble, '正在生成办公文档... 已生成 ' + data.chars + ' 字');
        }
      }
    } else if (event === 'delta') {
      const piece = (data && data.text) || '';
      if (!piece) return;
      if (!gotDelta) { gotDelta = true; acc = ''; stream.bubble.classList.remove('loading'); stream.bubble.classList.add('streaming'); }
      acc += piece;
      throttledPaint();
    } else if (event === 'error') {
      errorMsg = (data && data.message) || '生成失败';
    } else if (event === 'done') {
      finalEvent = data || {};
    }
  };

  try {
    els.chat.classList.add('generating');
    await streamChat({ message: wireText, mode, attachments: readyAtts.map(a => a.id) }, handleEvent);
  } catch (e) {
    errorMsg = errorMsg || e.message || '请求失败';
  } finally {
    els.chat.classList.remove('generating');
  }

  // finalize bubble
  const doneMsg = finalEvent && finalEvent.message ? finalEvent.message : null;
  let finalContent = doneMsg && typeof doneMsg.content === 'string' ? doneMsg.content : acc;
  let isError = !!(doneMsg && doneMsg.kind === 'error') || (!doneMsg && errorMsg);
  if (!finalContent && errorMsg) finalContent = '生成失败：' + errorMsg;
  if (!finalContent) finalContent = '未收到有效回复，请重试。';
  stream.bubble.classList.remove('streaming');
  finalized = true;
  stream.bubble.innerHTML = renderMarkdown(finalContent);
  if (!isError && finalContent) addAssistantTools(stream.bubble, finalContent);
  if (doneMsg && doneMsg.files && doneMsg.files.length) {
    stream.bubble.insertAdjacentHTML('beforeend', fileCardsHTML(doneMsg.files));
  }
  if (doneMsg && doneMsg.sources && doneMsg.sources.length) {
    stream.bubble.insertAdjacentHTML('beforeend', sourcesHTML(doneMsg.sources));
  }
  if (doneMsg && doneMsg.raw_snippet) {
    const details = document.createElement('details');
    details.className = 'raw';
    details.innerHTML = '<summary>查看模型原始输出（未通过 JSON 校验）</summary><pre>' + esc(doneMsg.raw_snippet) + '</pre>';
    stream.bubble.appendChild(details);
  }
  if (isError) stream.bubble.classList.add('error-text');
  if (finalEvent && finalEvent.stats && doneMsg) {
    const stats = finalEvent.stats;
    let metaText = '';
    if (doneMsg.kind === 'office') {
      const suffix = stats.file_type ? ' · ' + String(stats.file_type).toUpperCase() : '';
      if (stats.reused) metaText = '已重新提供上一份文件' + suffix;
      else if (stats.game_fallback) metaText = '已使用内置验证版游戏引擎生成' + suffix;
      else if (stats.recovered_from_code) metaText = '已从模型代码块保存为 ' + String(stats.file_type || 'file').toUpperCase() + ' 文件';
      else metaText = '办公文档已生成 · 模型 ' + (stats.model || '') + suffix;
    } else if (doneMsg.kind === 'search') {
      metaText = '联网搜索 · ' + (doneMsg.sources ? doneMsg.sources.length : 0) + ' 个来源 · 模型 ' + (stats.model || '');
    } else if (doneMsg.kind === 'code' && (stats.checked && stats.checked.length || stats.repaired)) {
      metaText = '代码已校验' + (stats.repaired ? '并自动修复' : '') +
        (stats.checked && stats.checked.length ? ' · ' + stats.checked.join('/') : '') + ' · 模型 ' + (stats.model || '');
    }
    if (metaText) {
      const meta = document.createElement('div');
      meta.className = 'msg-meta';
      meta.textContent = metaText;
      stream.wrap.insertAdjacentElement('afterend', meta);
    }
  }
  scrollBottom();
  setBusyUI(false);
  if (isError && errorMsg) toast('生成失败：' + errorMsg, 4200);
  await refreshHistoryQuiet();
  if (!state.history.length) {
    // server rejected request (e.g. validation) and didn't store turn; keep DOM but allow continued use
  }
}

async function resetConversation() {
  if (state.busy) { toast('正在生成中，请稍候'); return; }
  try {
    const r = await fetch('/api/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || 'HTTP ' + r.status);
    state.history = [];
    applyState(j.state);
    els.messages.innerHTML = '';
    setMode('auto');
    els.welcome.style.display = '';
    replayAnimation(els.welcome);
    renderSuggestions();
    updateHeader();
    els.input.value = '';
    autoSize();
    els.input.focus();
    toast('已开始新对话，记忆已清空');
  } catch (e) {
    toast('清空失败：' + e.message);
  }
}

function autoSize() {
  const ta = els.input;
  ta.style.height = 'auto';
  // Quantize to whole text lines (line-height 24 + 20px padding) so the single
  // line state stays exactly 44px and growth happens in smooth 24px steps.
  const lines = Math.max(1, Math.round((ta.scrollHeight - 20) / 24));
  const capped = lines > 5;
  ta.style.height = (capped ? 160 : lines * 24 + 20) + 'px';
  ta.classList.toggle('scrollable', capped);
}

function bindEvents() {
  els.workToggle.addEventListener('click', () => {
    if (state.busy) { toast('正在生成中，请稍候'); return; }
    setMode(state.mode === 'work' ? 'auto' : 'work');
  });
  els.workList.addEventListener('click', (e) => {
    const row = e.target.closest('.file-row');
    if (!row) return;
    if (row.dataset.dir === '1') loadWork(row.dataset.path || '');
    else if (row.dataset.path) openWork(row.dataset.path);
  });
  els.workChangeRoot.addEventListener('click', changeWorkRoot);
  els.workRefresh.addEventListener('click', () => loadWork(state.workPath));
  els.workNewFile.addEventListener('click', newWorkFile);
  els.workNewDir.addEventListener('click', newWorkDir);
  els.editorSave.addEventListener('click', saveWork);
  els.editor.addEventListener('input', () => {
    state.editorDirty = true;
    setEditorStatus('未保存的修改.');
  });
  document.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const target = e.target.closest && e.target.closest('.ripple');
    if (target) spawnRipple(target, e.clientX, e.clientY);
  }, { passive: true });
  document.addEventListener('keydown', (e) => {
    if (e.repeat || (e.key !== 'Enter' && e.key !== ' ')) return;
    const target = e.target.closest && e.target.closest('.ripple');
    if (!target) return;
    const rect = target.getBoundingClientRect();
    spawnRipple(target, rect.left + rect.width / 2, rect.top + rect.height / 2);
  });
  document.addEventListener('click', (e) => {
    const btn = e.target.closest && e.target.closest('.code-copy');
    if (!btn) return;
    const block = btn.closest('.code-block');
    const code = block && block.querySelector('code');
    if (!code) return;
    copyCodeText(code.textContent.replace(/\n$/, ''), btn);
  });
  els.newChat.addEventListener('click', resetConversation);
  els.clearMem.addEventListener('click', resetConversation);
  els.input.addEventListener('input', autoSize);
  els.input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      sendMessage();
    }
  });
  els.composer.addEventListener('submit', (e) => {
    e.preventDefault();
    sendMessage();
  });
}

function spawnRipple(target, clientX, clientY) {
  if (!target || target.disabled || target.getAttribute('aria-disabled') === 'true') return;
  const rect = target.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const size = Math.hypot(rect.width, rect.height);
  const wave = document.createElement('span');
  wave.className = 'ripple-wave';
  wave.style.width = wave.style.height = size + 'px';
  wave.style.left = (clientX - rect.left - size / 2) + 'px';
  wave.style.top = (clientY - rect.top - size / 2) + 'px';
  target.appendChild(wave);
  const cleanup = () => wave.remove();
  wave.addEventListener('animationend', cleanup, { once: true });
  setTimeout(cleanup, 900);
}

function workPathJoin(dir, name) {
  const base = (!dir || dir === '.') ? '' : dir.replace(/\/$/, '') + '/';
  return base + name;
}

function setEditorStatus(text, kind) {
  els.editorStatus.textContent = text || '';
  els.editorStatus.className = 'editor-status' + (kind ? ' ' + kind : '');
}

function renderWork() {
  const cur = state.workPath && state.workPath !== '.' ? state.workPath : '';
  els.workPath.textContent = '/' + cur;
  let html = '';
  let rowIndex = 0;
  if (cur) {
    html += '<button type="button" class="file-row is-dir ripple" style="--i:' + rowIndex++ + '" data-dir="' + esc(state.workParent || '') + '">' +
      '<span class="row-icon">↩</span><span class="row-name">返回上级</span><span class="row-meta">目录</span></button>';
  }
  for (const e of state.workEntries) {
    const icon = e.dir ? '▸' : ({ '.md': 'M', '.py': 'Py', '.js': 'JS', '.html': '<>' }[e.ext] || '•');
    const meta = e.dir ? '目录' : fmtSize(e.size);
    html += '<button type="button" class="file-row ripple ' + (e.dir ? 'is-dir' : 'is-file') + '" style="--i:' + rowIndex++ + '" data-path="' + esc(e.path) + '" data-dir="' + (e.dir ? '1' : '0') + '">' +
      '<span class="row-icon">' + esc(icon) + '</span><span class="row-name">' + esc(e.name) + '</span>' +
      '<span class="row-meta">' + esc(meta) + '</span></button>';
  }
  if (!state.workEntries.length && !cur) html = '<div class="empty-state">目录为空<br><span>点击右上角“新建文件”开始编辑</span></div>';
  els.workList.innerHTML = html;
}

async function loadWork(path) {
  const p = path == null ? (state.workPath || '') : path;
  try {
    const data = await getJSON('/api/work/list?path=' + encodeURIComponent(p || ''));
    state.workPath = data.path || '.';
    state.workParent = data.parent || '';
    state.workEntries = data.entries || [];
    els.workRoot.value = data.root || state.workRoot;
    renderWork();
  } catch (e) {
    toast('目录读取失败: ' + e.message, 4200);
  }
}

async function openWork(path) {
  try {
    const data = await getJSON('/api/work/read?path=' + encodeURIComponent(path));
    state.editorPath = data.path;
    state.editorExists = true;
    state.editorDirty = false;
    els.editor.value = data.content || '';
    els.editorName.textContent = data.path + ' · ' + fmtSize(data.size);
    els.editorSave.disabled = !data.editable;
    els.editorDownload.href = '/api/work/download?path=' + encodeURIComponent(data.path);
    els.editorDownload.classList.remove('hidden');
    setEditorStatus(data.editable ? '已读取, 修改后点击保存.' : '该文件类型不支持在线编辑, 仅可查看和下载.', data.editable ? '' : 'err');
  } catch (e) {
    toast('文件读取失败: ' + e.message, 4200);
  }
}

async function saveWork() {
  if (!state.editorPath) { toast('请先打开或新建文件'); return; }
  if (state.editorExists && !window.confirm('文件已存在, 覆盖前会自动生成 .bak 备份. 确认保存?')) return;
  if (!state.workProject && !window.confirm('当前目录在项目外, 确认写入该文件?')) return;
  try {
    const r = await fetch('/api/work/write', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: state.editorPath, content: els.editor.value,
        overwrite: !!state.editorExists, confirm: true }),
    });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || '保存失败');
    state.editorExists = true;
    state.editorDirty = false;
    els.editorName.textContent = j.file.path + ' · ' + fmtSize(j.file.size);
    setEditorStatus('已保存' + (j.file.backup ? ', 备份: ' + j.file.backup : ''), 'ok');
    els.editorDownload.href = '/api/work/download?path=' + encodeURIComponent(j.file.path);
    els.editorDownload.classList.remove('hidden');
    await loadWork(state.workPath);
  } catch (e) {
    setEditorStatus('保存失败: ' + e.message, 'err');
    toast('保存失败: ' + e.message, 4200);
  }
}

async function newWorkFile() {
  const name = window.prompt('新文件名, 例如 notes.md');
  if (!name) return;
  state.editorPath = workPathJoin(state.workPath, name.trim());
  state.editorExists = false;
  state.editorDirty = true;
  els.editor.value = '';
  els.editorName.textContent = state.editorPath + ' · 新文件';
  els.editorSave.disabled = false;
  els.editorDownload.classList.add('hidden');
  setEditorStatus('新文件尚未保存, 写入内容后点击保存.');
  els.editor.focus();
}

async function newWorkDir() {
  const name = window.prompt('新目录名');
  if (!name) return;
  try {
    const r = await fetch('/api/work/mkdir', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: workPathJoin(state.workPath, name.trim()) }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || '创建失败');
    toast('目录已创建: ' + j.dir.path);
    await loadWork(state.workPath);
  } catch (e) { toast('创建目录失败: ' + e.message, 4200); }
}

async function changeWorkRoot() {
  const p = window.prompt('输入要操作的工作目录绝对路径');
  if (!p) return;
  let confirm = true;
  try {
    const r = await fetch('/api/work/root', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: p, confirm: false }) });
    const j = await r.json();
    if (r.ok && j.ok) { applyState(j.state); state.workPath = ''; await loadWork(''); toast('工作目录已切换'); return; }
    if (j.error && j.error.indexOf('确认') >= 0) {
      if (!window.confirm('该目录不在项目内. 只提供列目录, 读取, 新建和带备份的覆盖保存, 不提供删除. 确认使用?')) return;
      const r2 = await fetch('/api/work/root', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: p, confirm: true }) });
      const j2 = await r2.json();
      if (!r2.ok || !j2.ok) throw new Error(j2.error || '切换失败');
      applyState(j2.state); state.workPath = ''; await loadWork(''); toast('工作目录已切换'); return;
    }
    throw new Error(j.error || '切换失败');
  } catch (e) { toast('切换目录失败: ' + e.message, 4200); }
}

async function boot() {
  bindEvents();
  setMode('auto');
  renderSuggestions();
  const st = await refreshState();
  try {
    const data = await getJSON('/api/history');
    state.history = data.messages || [];
  } catch (e) {
    state.history = [];
  }
  renderHistory();
  if (st && !st.ready) {
    setStatus('err', '模型启动失败，请查看终端日志');
    els.busyHint.textContent = st.error ? '模型错误: ' + st.error.slice(0, 60) : '';
  }
  els.input.focus();
}


/* ------------------------- Multimodal: images + voice ------------------------- */
const MAX_ATTACH = 4;
const MAX_IMAGE_BYTES = 12 * 1024 * 1024;
const SPEAK_ICON = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M3 10v4h4l5 4V6L7 10H3zm13.5 2a4.5 4.5 0 00-2.5-4v8a4.5 4.5 0 002.5-4zM14 3.2v2.1a7 7 0 010 13.4v2.1a9 9 0 000-17.6z" fill="currentColor"/></svg>';
const mmEls = {
  attachBtn: document.querySelector('#attachBtn'),
  micBtn: document.querySelector('#micBtn'),
  imageInput: document.querySelector('#imageInput'),
  tray: document.querySelector('#attachTray'),
  lightbox: document.querySelector('#lightbox'),
  lightboxImg: document.querySelector('#lightboxImg'),
  lightboxCap: document.querySelector('#lightboxCap'),
  lightboxClose: document.querySelector('#lightboxClose'),
  composerWrap: document.querySelector('#composerWrap'),
};
state.attachments = state.attachments || [];
state.pendingUploads = state.pendingUploads || 0;
state.listening = false;
state.rec = null;
state.speakingBtn = null;
state.voiceBase = '';

function attachmentsHTML(list) {
  if (!Array.isArray(list) || !list.length) return '';
  return '<div class="msg-images">' + list.map((a) => {
    if (!a || !a.url) return '';
    return '<button class="msg-image-btn" type="button" data-full="' + esc(a.url) + '" data-name="' + esc(a.name || '图片') + '" title="点击查看大图">' +
      '<img src="' + esc(a.url) + '" alt="' + esc(a.name || '图片') + '" loading="lazy"></button>';
  }).join('') + '</div>';
}

function renderAttachTray() {
  if (!mmEls.tray) return;
  if (!state.attachments.length) {
    mmEls.tray.classList.add('hidden');
    mmEls.tray.innerHTML = '';
    return;
  }
  mmEls.tray.classList.remove('hidden');
  mmEls.tray.innerHTML = state.attachments.map((a) => {
    let status = '正在识别文字...';
    if (a.status === 'ready') {
      const n = a.meta && a.meta.ocr_lines ? a.meta.ocr_lines : 0;
      status = n ? ('已识别 ' + n + ' 行文字') : '图片已就绪';
    } else if (a.status === 'error') {
      status = '识别失败：' + (a.error || '请移除后重试');
    }
    return '<div class="attach-item ' + esc(a.status) + '">' +
      '<img src="' + esc(a.preview) + '" alt="">' +
      '<div class="attach-info"><span class="attach-name">' + esc(a.name) + '</span>' +
      '<span class="attach-status ' + (a.status === 'error' ? 'err' : '') + '">' + esc(status) + '</span></div>' +
      '<button class="attach-remove" type="button" data-key="' + esc(a.key) + '" aria-label="移除图片" title="移除">×</button></div>';
  }).join('');
}

function clearAttachments() {
  for (const a of state.attachments) {
    if (a.preview && String(a.preview).startsWith('blob:')) {
      try { URL.revokeObjectURL(a.preview); } catch (e) {}
    }
  }
  state.attachments = [];
  renderAttachTray();
}

function removeAttachment(key) {
  const idx = state.attachments.findIndex(a => a.key === key);
  if (idx < 0) return;
  const a = state.attachments[idx];
  if (a.preview && String(a.preview).startsWith('blob:')) {
    try { URL.revokeObjectURL(a.preview); } catch (e) {}
  }
  state.attachments.splice(idx, 1);
  renderAttachTray();
}

function fileToDataURL(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result || ''));
    r.onerror = () => reject(new Error('读取图片失败'));
    r.readAsDataURL(file);
  });
}

async function uploadImage(file, item) {
  try {
    const dataUrl = await fileToDataURL(file);
    const resp = await fetch('/api/uploads', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: file.name || '图片', data_url: dataUrl }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) throw new Error(data.error || '上传失败');
    item.id = data.item.id;
    item.meta = data.item;
    item.status = 'ready';
    if (item.preview && String(item.preview).startsWith('blob:')) {
      try { URL.revokeObjectURL(item.preview); } catch (e) {}
    }
    item.preview = data.item.url;
  } catch (e) {
    item.status = 'error';
    item.error = e.message || '识别失败';
    toast('图片识别失败：' + item.error, 3600);
  } finally {
    state.pendingUploads = Math.max(0, state.pendingUploads - 1);
    renderAttachTray();
  }
}

function addImageFiles(fileList) {
  const files = Array.from(fileList || []).filter(f => f && /^image\//i.test(f.type || ''));
  if (!files.length) { toast('请选择图片文件（PNG / JPG / WEBP / GIF / BMP）'); return; }
  let added = 0;
  for (const file of files) {
    if (state.attachments.length >= MAX_ATTACH) { toast('最多同时上传 ' + MAX_ATTACH + ' 张图片'); break; }
    if (file.size > MAX_IMAGE_BYTES) { toast('单张图片不能超过 12 MB：' + file.name); continue; }
    const item = {
      key: 'att_' + Date.now() + '_' + Math.random().toString(36).slice(2, 7),
      name: file.name || '图片',
      preview: URL.createObjectURL(file),
      status: 'analyzing', id: '', meta: null, error: '',
    };
    state.attachments.push(item);
    state.pendingUploads += 1;
    added += 1;
    uploadImage(file, item);
  }
  if (added) renderAttachTray();
}

function openLightbox(src, caption) {
  if (!mmEls.lightbox || !src) return;
  mmEls.lightboxImg.src = src;
  mmEls.lightboxCap.textContent = caption || '';
  mmEls.lightbox.classList.remove('hidden');
}

function closeLightbox() {
  if (!mmEls.lightbox) return;
  mmEls.lightbox.classList.add('hidden');
  mmEls.lightboxImg.removeAttribute('src');
}

function addAssistantTools(bubble, text) {
  if (!bubble || !text) return;
  if (bubble.querySelector('.msg-tools')) return;
  const tools = document.createElement('div');
  tools.className = 'msg-tools';
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'msg-tool-btn speak-btn ripple';
  btn.title = '朗读这条回复';
  btn.innerHTML = SPEAK_ICON + '<span>朗读</span>';
  btn.addEventListener('click', () => toggleSpeak(text, btn));
  tools.appendChild(btn);
  bubble.appendChild(tools);
}

function plainForSpeech(src) {
  return String(src || '')
    .replace(/```[\s\S]*?```/g, ' 代码块已省略。 ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/[*_>#|]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 1600);
}

function resetSpeakBtn(btn) {
  if (!btn) return;
  btn.classList.remove('speaking');
  const span = btn.querySelector('span');
  if (span) span.textContent = '朗读';
  btn.title = '朗读这条回复';
}

function toggleSpeak(text, btn) {
  if (!('speechSynthesis' in window) || typeof SpeechSynthesisUtterance === 'undefined') {
    toast('当前浏览器不支持语音朗读');
    return;
  }
  const synth = window.speechSynthesis;
  if (state.speakingBtn === btn && (synth.speaking || synth.pending)) {
    synth.cancel();
    resetSpeakBtn(btn);
    state.speakingBtn = null;
    return;
  }
  if (state.speakingBtn && state.speakingBtn !== btn) resetSpeakBtn(state.speakingBtn);
  const plain = plainForSpeech(text);
  if (!plain) { toast('没有可朗读的内容'); return; }
  synth.cancel();
  const u = new SpeechSynthesisUtterance(plain);
  u.lang = 'zh-CN';
  u.rate = 1.05;
  u.pitch = 1;
  try {
    const voices = synth.getVoices ? synth.getVoices() : [];
    const zh = voices.find(v => /^zh([-_]|$)/i.test(v.lang || '') && /xiaoxiao|yunxi|huihui|yaoyao|microsoft/i.test(v.name || '')) ||
               voices.find(v => /^zh([-_]|$)/i.test(v.lang || ''));
    if (zh) u.voice = zh;
  } catch (e) {}
  const reset = () => {
    resetSpeakBtn(btn);
    if (state.speakingBtn === btn) state.speakingBtn = null;
  };
  u.onend = reset;
  u.onerror = reset;
  state.speakingBtn = btn;
  btn.classList.add('speaking');
  btn.title = '停止朗读';
  const span = btn.querySelector('span');
  if (span) span.textContent = '停止';
  synth.speak(u);
}

function bindVoiceInput() {
  if (!mmEls.micBtn) return;
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    mmEls.micBtn.classList.add('unsupported');
    mmEls.micBtn.title = '当前浏览器不支持语音输入（建议 Chrome / Edge）';
  }
  mmEls.micBtn.addEventListener('click', () => {
    if (!SR) { toast('当前浏览器不支持语音识别，请使用 Chrome 或 Edge'); return; }
    if (state.listening && state.rec) {
      try { state.rec.stop(); } catch (e) {}
      return;
    }
    try {
      const rec = new SR();
      rec.lang = 'zh-CN';
      rec.interimResults = true;
      rec.continuous = false;
      rec.maxAlternatives = 1;
      state.voiceBase = els.input.value ? (els.input.value.replace(/\s+$/, '') + ' ') : '';
      rec.onstart = () => {
        state.listening = true;
        mmEls.micBtn.classList.add('recording');
        mmEls.micBtn.title = '点击停止语音输入';
      };
      rec.onresult = (event) => {
        let transcript = '';
        for (let i = 0; i < event.results.length; i++) transcript += event.results[i][0].transcript;
        els.input.value = (state.voiceBase + transcript).trimStart();
        autoSize();
      };
      rec.onerror = (event) => {
        const code = event && event.error;
        if (code !== 'aborted') {
          const msg = code === 'not-allowed' ? '麦克风权限被拒绝，请在浏览器地址栏允许麦克风' :
                      code === 'no-speech' ? '没有听到语音，请再试一次' : '语音识别失败';
          toast(msg);
        }
      };
      rec.onend = () => {
        state.listening = false;
        state.rec = null;
        mmEls.micBtn.classList.remove('recording');
        mmEls.micBtn.title = '语音输入';
        els.input.focus();
      };
      state.rec = rec;
      rec.start();
      toast('正在聆听，请说话...', 1800);
    } catch (e) {
      toast('无法启动语音输入：' + (e.message || '请检查麦克风'));
    }
  });
}

function initMultimodal() {
  if (mmEls.attachBtn && mmEls.imageInput) {
    mmEls.attachBtn.addEventListener('click', () => mmEls.imageInput.click());
    mmEls.imageInput.addEventListener('change', () => {
      addImageFiles(mmEls.imageInput.files);
      mmEls.imageInput.value = '';
    });
  }
  if (mmEls.tray) {
    mmEls.tray.addEventListener('click', (e) => {
      const btn = e.target.closest('.attach-remove');
      if (btn) removeAttachment(btn.dataset.key || '');
    });
  }
  if (els.input) {
    els.input.addEventListener('paste', (e) => {
      const items = e.clipboardData && e.clipboardData.items;
      if (!items) return;
      const files = [];
      for (const it of items) {
        if (it.kind === 'file' && /^image\//i.test(it.type || '')) {
          const f = it.getAsFile();
          if (f) files.push(f);
        }
      }
      if (files.length) {
        e.preventDefault();
        addImageFiles(files);
      }
    });
  }
  if (mmEls.composerWrap) {
    mmEls.composerWrap.addEventListener('dragover', (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) {
        e.preventDefault();
        mmEls.composerWrap.classList.add('dragging');
      }
    });
    mmEls.composerWrap.addEventListener('dragleave', () => mmEls.composerWrap.classList.remove('dragging'));
    mmEls.composerWrap.addEventListener('drop', (e) => {
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      if (Array.from(e.dataTransfer.types || []).includes('Files')) {
        e.preventDefault();
        mmEls.composerWrap.classList.remove('dragging');
        addImageFiles(e.dataTransfer.files);
      }
    });
  }
  if (els.messages) {
    els.messages.addEventListener('click', (e) => {
      const btn = e.target.closest('.msg-image-btn');
      if (btn) openLightbox(btn.dataset.full || '', btn.dataset.name || '图片');
    });
  }
  if (mmEls.lightboxClose) mmEls.lightboxClose.addEventListener('click', closeLightbox);
  if (mmEls.lightbox) {
    mmEls.lightbox.addEventListener('click', (e) => { if (e.target === mmEls.lightbox) closeLightbox(); });
  }
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeLightbox(); });
  bindVoiceInput();
}

initMultimodal();

boot();
