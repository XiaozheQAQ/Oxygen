/* Oxygen web agent front-end (vanilla JS, no external dependencies) */
const state = {
  mode: 'office',
  officeType: 'auto',
  models: [],
  current: null,
  history: [],
  busy: false,
  ready: false,
  error: '',
  llmPort: '',
  context: 0,
};

const $ = (s) => document.querySelector(s);
const els = {
  newChat: $('#newChat'),
  clearMem: $('#clearMem'),
  modeSwitch: $('#modeSwitch'),
  officeOptions: $('#officeOptions'),
  typeGrid: $('#typeGrid'),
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
    `<button class="suggestion" type="button" data-i="${i}">
      <span class="s-tag">${esc(s.tag)}</span>
      <span class="s-title">${esc(s.title)}</span>
      <span class="s-sub">${esc(s.sub)}</span>
    </button>`).join('');
  els.suggestions.querySelectorAll('.suggestion').forEach((btn) => {
    btn.addEventListener('click', () => {
      const s = items[Number(btn.dataset.i)];
      if (state.busy) { toast('正在生成中，请稍候'); return; }
      if (s.mode) setMode(s.mode);
      if (s.type) setType(s.type);
      els.input.value = s.prompt;
      autoSize();
      sendMessage();
    });
  });
}

function updateHeader() {
  const t = state.officeType;
  if (state.mode === 'office') {
    els.modeTitle.textContent = '办公文档助手';
    const map = {
      auto: ['描述需求，自动判断并生成 Word、PPT 或 Excel 文件', '描述你想完成的办公任务，例如：帮我做一份季度工作总结...'],
      docx: ['生成 Word 文档：报告、通知、方案、纪要、合同等', '描述 Word 文档主题、对象和包含的章节...'],
      pptx: ['生成 PPT 演示文稿：汇报、课件、路演、发布会等', '描述 PPT 主题、受众和希望包含的重点内容...'],
      xlsx: ['生成 Excel 表格：台账、报表、预算、排期、统计表等', '描述表格用途、需要哪些列和示例数据...'],
    };
    els.modeSub.textContent = map[t][0];
    els.input.placeholder = map[t][1];
    els.officeOptions.style.display = '';
    els.welcomeText.textContent = '直接说出需求，我会生成可下载的 Word、PPT 或 Excel 文档，也可以回答办公与知识问题。';
  } else {
    els.modeTitle.textContent = '百科问答助手';
    els.modeSub.textContent = '概念解释 · 原理分析 · 学习与办公建议';
    els.input.placeholder = '输入你想了解的问题，比如：为什么 BFS 能保证最短路径？';
    els.officeOptions.style.display = 'none';
    els.welcomeText.textContent = '我是 Oxygen 小百科，擅长把概念、原理和方法讲清楚。默认给出完整解释，也可以问我办公软件怎么用。';
  }
}

function setMode(mode) {
  state.mode = mode === 'encyclopedia' ? 'encyclopedia' : 'office';
  els.modeSwitch.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.mode === state.mode));
  updateHeader();
  renderSuggestions();
}

function setType(type) {
  state.officeType = ['auto', 'docx', 'pptx', 'xlsx'].includes(type) ? type : 'auto';
  els.typeGrid.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.type === state.officeType));
  updateHeader();
}

function renderModels() {
  if (!state.models.length) {
    els.modelList.innerHTML = '<div class="loading-line">没有可用模型</div>';
    return;
  }
  els.modelList.innerHTML = state.models.map((m) => `
    <button class="model-item ${m.active ? 'active' : ''}" type="button" data-key="${esc(m.key)}">
      <div class="m-top"><span>${esc(m.name)}</span><span class="m-badge">${esc(m.badge || '模型')}</span></div>
      <div class="m-desc">${esc(m.desc || '')}</div>
      ${m.active ? '<span class="m-check">当前</span>' : ''}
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
    const typ = ['docx', 'pptx', 'xlsx'].includes(f.type) ? f.type : 'docx';
    const label = { docx: 'DOCX', pptx: 'PPTX', xlsx: 'XLSX' }[typ];
    const sub = (f.title ? f.title + ' · ' : '') + fmtSize(f.size);
    return `<a class="file-card" href="${esc(f.url)}" download="${esc(f.name)}" target="_blank" rel="noopener">
      <span class="file-icon ${typ}">${label}</span>
      <span class="file-info"><span class="file-name">${esc(f.name)}</span><span class="file-sub">${esc(sub)}</span></span>
      <span class="file-dl">下载</span>
    </a>`;
  }).join('') + '</div>';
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
  const officeType = state.officeType;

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
      if (mode === 'office' && !gotDelta) {
        setBubbleStatus(stream.bubble, officeType === 'auto' ? '正在生成办公内容...' : '正在生成 ' + officeType.toUpperCase() + ' 文件...');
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
      if (!gotDelta) { gotDelta = true; acc = ''; stream.bubble.classList.remove('loading'); }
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
    await streamChat({ message: text, mode, office_type: officeType }, handleEvent);
  } catch (e) {
    errorMsg = errorMsg || e.message || '请求失败';
  }

  // finalize bubble
  const doneMsg = finalEvent && finalEvent.message ? finalEvent.message : null;
  let finalContent = doneMsg && typeof doneMsg.content === 'string' ? doneMsg.content : acc;
  let isError = !!(doneMsg && doneMsg.kind === 'error') || (!doneMsg && errorMsg);
  if (!finalContent && errorMsg) finalContent = '生成失败：' + errorMsg;
  if (!finalContent) finalContent = '未收到有效回复，请重试。';
  stream.bubble.innerHTML = renderMarkdown(finalContent);
  if (doneMsg && doneMsg.files && doneMsg.files.length) {
    stream.bubble.insertAdjacentHTML('beforeend', fileCardsHTML(doneMsg.files));
  }
  if (doneMsg && doneMsg.raw_snippet) {
    const details = document.createElement('details');
    details.className = 'raw';
    details.innerHTML = '<summary>查看模型原始输出（未通过 JSON 校验）</summary><pre>' + esc(doneMsg.raw_snippet) + '</pre>';
    stream.bubble.appendChild(details);
  }
  if (isError) stream.bubble.classList.add('error-text');
  if (finalEvent && finalEvent.stats && doneMsg && doneMsg.kind === 'office') {
    const meta = document.createElement('div');
    meta.className = 'msg-meta';
    meta.textContent = '办公文档已生成 · 模型 ' + (finalEvent.stats.model || '') +
      (finalEvent.stats.file_type ? ' · ' + String(finalEvent.stats.file_type).toUpperCase() : '');
    stream.wrap.appendChild(meta);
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
  els.input.style.height = Math.min(150, els.input.scrollHeight) + 'px';
}

function bindEvents() {
  els.modeSwitch.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-mode]');
    if (!btn || state.busy) return;
    setMode(btn.dataset.mode);
  });
  els.typeGrid.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-type]');
    if (!btn || state.busy) return;
    setType(btn.dataset.type);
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

async function boot() {
  bindEvents();
  setMode('office');
  setType('auto');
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
