/* Oxygen web agent front-end (vanilla JS, no external dependencies) */
const state = {
  mode: 'office',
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
  modeSwitch: $('#modeSwitch'),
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

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function renderMarkdown(src) {
  src = String(src || '').replace(/\r\n/g, '\n');
  const blocks = [];
  src = src.replace(/```[a-zA-Z0-9_-]*\n?([\s\S]*?)```/g, (m, code) => {
    blocks.push(esc(code.replace(/\n$/, '')));
    return '\u0001' + (blocks.length - 1) + '\u0002';
  });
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
  html = html.replace(/\u0001(\d+)\u0002/g, (m, i) => '<pre><code>' + blocks[i] + '</code></pre>');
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
  if (state.mode === 'office') {
    return [
      { tag: 'Word', title: '市场部季度工作总结', sub: '含工作概述、成果、问题与计划', mode: 'office', type: 'docx',
        prompt: '请帮我做一份市场部2026年第四季度工作总结 Word 文档，包含工作概述、主要成果、存在问题和下季度计划。' },
      { tag: 'PPT', title: '新产品发布演示', sub: '5 页以上，含亮点与要点', mode: 'office', type: 'pptx',
        prompt: '请生成一份公司新产品发布会 PPT，产品是智能会议纪要助手，面向企业客户。' },
      { tag: 'Excel', title: '差旅费用报销台账', sub: '含表头、示例数据与合计列', mode: 'office', type: 'xlsx',
        prompt: '请做一个公司差旅费用报销台账 Excel 表格，包含日期、申请人、部门、事由、交通费、住宿费、合计和审批状态，并填入几行示例数据。' },
      { tag: 'Word', title: '项目启动会议纪要', sub: '会议信息、讨论要点与行动项', mode: 'office', type: 'docx',
        prompt: '请生成一份项目启动会议纪要 Word 文档，项目名称为智慧校园升级，包含会议信息、讨论要点、行动项和后续安排。' },
    ];
  }
  if (state.mode === 'search') {
    return [
      { tag: '前端', title: 'Layui CDN 官方引入方式', sub: '检索官方文档与可用 CDN 地址', mode: 'search',
        prompt: 'Layui 最新版 CDN 怎么引入？请给出官方地址和示例。' },
      { tag: '游戏', title: 'HTML5 贪吃蛇实现要点', sub: '检索 Canvas 游戏循环与常见问题', mode: 'search',
        prompt: 'HTML5 Canvas 贪吃蛇游戏怎么实现？有哪些关键步骤和常见坑？' },
      { tag: '资讯', title: '本地大模型最新进展', sub: '检索近期公开资料并附来源', mode: 'search',
        prompt: '最近本地大模型推理和量化有哪些值得关注的新进展？' },
      { tag: '生活', title: '周末短途出行建议', sub: '结合实时网页信息整理', mode: 'search',
        prompt: '帮我搜索周末适合短途放松的活动建议，并给出参考来源。' },
    ];
  }
  if (state.mode === 'code') {
    return [
      { tag: 'Python', title: '统计单词出现次数', sub: '字典统计并按次数排序', mode: 'code',
        prompt: '用 Python 写一个函数，统计字符串中每个单词出现的次数并按次数排序。' },
      { tag: 'JavaScript', title: '防抖函数', sub: '实现并说明使用场景', mode: 'code',
        prompt: '用 JavaScript 写一个防抖函数，并说明使用场景。' },
      { tag: 'SQL', title: '部门工资前三', sub: '窗口函数写法', mode: 'code',
        prompt: '用 SQL 查询每个部门工资最高的前三名员工。' },
      { tag: 'Excel', title: '多条件求和公式', sub: 'SUMIFS 用法与示例', mode: 'code',
        prompt: '用 Excel 公式统计满足多个条件的销售额，并给出公式说明。' },
    ];
  }
  return [
    { tag: '算法', title: '为什么 BFS 能保证最短路径？', sub: '从逐层扩展讲清原因', mode: 'encyclopedia',
      prompt: '为什么 BFS 能保证最终结果是最短路径？' },
    { tag: '天文', title: '介绍一下太阳系', sub: '结构、行星与演化', mode: 'encyclopedia',
      prompt: '介绍一下太阳系，包括主要成员、结构特点和形成过程。' },
    { tag: '计算机', title: '什么是量子计算？', sub: '概念、原理与用途', mode: 'encyclopedia',
      prompt: '什么是量子计算？它和经典计算有什么区别？' },
    { tag: '物理', title: '为什么天空是蓝色的？', sub: '光的散射与日常现象', mode: 'encyclopedia',
      prompt: '为什么天空是蓝色的？为什么日落时又会偏红？' },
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
      if (s.mode) setMode(s.mode);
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
  if (state.mode === 'search') {
    els.modeTitle.textContent = '联网搜索';
    els.modeSub.textContent = '实时检索公开网页 · 整理答案 · 附来源链接';
    els.input.placeholder = '输入要搜索的问题，例如：Layui 最新 CDN 怎么引入？';
    els.welcomeText.textContent = '我会联网检索公开网页，结合来源整理答案，并在下方列出参考链接。';
    return;
  }
  if (state.mode === 'work') {
    els.modeTitle.textContent = '工作目录';
    els.modeSub.textContent = '列目录 · 读取 · 新建 · 覆盖保存（自动备份）· 不提供删除';
    els.welcomeText.textContent = '工作目录模式可以直接查看和编辑选定目录中的文本文件。';
    return;
  }
  if (state.mode === 'code') {
    els.modeTitle.textContent = '编码助手';
    els.modeSub.textContent = '思路说明 · 完整代码 · 使用示例';
    els.input.placeholder = '输入编程问题，例如：用 Python 写一个 LRU 缓存...';
    els.welcomeText.textContent = '我会给出思路、完整代码和使用示例，代码放在 Markdown 代码块中。';
    return;
  }
  if (state.mode === 'office') {
    els.modeTitle.textContent = '办公文档助手';
    els.modeSub.textContent = '描述需求，自动判断并生成 Word、PPT、Excel、Markdown、HTML 或 ZIP 文件';
    els.input.placeholder = '描述你想完成的任务，例如：做一个贪吃蛇游戏或季度工作总结...';
    els.welcomeText.textContent = '直接说出需求，我会自动判断并生成可下载的 Word、PPT、Excel、Markdown、HTML 或 ZIP 文件，也可以回答办公与知识问题。';
  } else {
    els.modeTitle.textContent = '百科问答助手';
    els.modeSub.textContent = '概念解释 · 原理分析 · 学习与办公建议';
    els.input.placeholder = '输入你想了解的问题，比如：为什么 BFS 能保证最短路径？';
    els.welcomeText.textContent = '我是 Oxygen 小百科，擅长把概念、原理和方法讲清楚。默认给出完整解释，也可以问我办公软件怎么用。';
  }
}

function setMode(mode) {
  state.mode = ['office', 'encyclopedia', 'search', 'code', 'work'].includes(mode) ? mode : 'office';
  els.modeSwitch.querySelectorAll('button').forEach((b) => {
    const active = b.dataset.mode === state.mode;
    b.classList.toggle('active', active);
    if (active) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  const isWork = state.mode === 'work';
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
  return '<div class="file-cards">' + files.map((f) => {
    const typ = ['docx', 'pptx', 'xlsx', 'md', 'html', 'zip'].includes(f.type) ? f.type : 'docx';
    const label = { docx: 'DOCX', pptx: 'PPTX', xlsx: 'XLSX', md: 'MD', html: 'HTML', zip: 'ZIP' }[typ];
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
  if (msg.role === 'user') bubble.textContent = msg.content;
  else bubble.innerHTML = renderMarkdown(msg.content);
  if (msg.role === 'assistant' && msg.files && msg.files.length) {
    bubble.insertAdjacentHTML('beforeend', fileCardsHTML(msg.files));
  }
  if (msg.role === 'assistant' && msg.sources && msg.sources.length) {
    bubble.insertAdjacentHTML('beforeend', sourcesHTML(msg.sources));
  }
  if (msg.role === 'assistant' && msg.kind === 'error') bubble.classList.add('error-text');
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
  if (!text) return;
  if (!state.ready) { toast('模型尚未就绪：' + (state.error || '请稍候')); return; }
  const mode = state.mode;

  // append user message to DOM
  els.welcome.style.display = 'none';
  appendStaticMessage({ role: 'user', content: text });
  els.input.value = '';
  autoSize();
  const stream = createAssistantStream();

  setBusyUI(true, mode === 'office' ? '正在生成办公文档...' : '正在思考...');
  let acc = '';
  let gotDelta = false;
  let finalEvent = null;
  let errorMsg = '';
  let lastProgress = 0;

  const handleEvent = (event, data) => {
    if (event === 'meta') {
      if (!gotDelta) {
        if (mode === 'office') setBubbleStatus(stream.bubble, '正在理解需求并准备文件...');
        else if (mode === 'search') setBubbleStatus(stream.bubble, '正在联网搜索...');
      }
    } else if (event === 'replace') {
      const full = (data && data.text) || '';
      if (full) {
        if (!gotDelta) { gotDelta = true; stream.bubble.classList.remove('loading'); stream.bubble.classList.add('streaming'); }
        acc = full;
        stream.bubble.innerHTML = renderMarkdown(acc);
        scheduleScroll();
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
      stream.bubble.innerHTML = renderMarkdown(acc);
      scheduleScroll();
    } else if (event === 'error') {
      errorMsg = (data && data.message) || '生成失败';
    } else if (event === 'done') {
      finalEvent = data || {};
    }
  };

  try {
    await streamChat({ message: text, mode }, handleEvent);
  } catch (e) {
    errorMsg = errorMsg || e.message || '请求失败';
  }

  // finalize bubble
  const doneMsg = finalEvent && finalEvent.message ? finalEvent.message : null;
  let finalContent = doneMsg && typeof doneMsg.content === 'string' ? doneMsg.content : acc;
  let isError = !!(doneMsg && doneMsg.kind === 'error') || (!doneMsg && errorMsg);
  if (!finalContent && errorMsg) finalContent = '生成失败：' + errorMsg;
  if (!finalContent) finalContent = '未收到有效回复，请重试。';
  stream.bubble.classList.remove('streaming');
  stream.bubble.innerHTML = renderMarkdown(finalContent);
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
  els.input.style.height = 'auto';
  els.input.style.height = Math.min(160, els.input.scrollHeight) + 'px';
}

function bindEvents() {
  els.modeSwitch.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-mode]');
    if (!btn || state.busy) return;
    setMode(btn.dataset.mode);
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
  setMode('office');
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

boot();
