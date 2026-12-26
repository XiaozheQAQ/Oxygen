/* Oxygen front-end helpers shared by the MUI UI: markdown rendering,
 * code blocks, SSE parsing and small utilities. Pure logic, no DOM writes. */

export const COPY_ICON_SVG = 'M16 1H4a2 2 0 0 0-2 2v14h2V3h12V1zm3 4H8a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11v14z';

export const CODE_LANG_LABELS = {
  cpp: 'C++', c: 'C', py: 'Python', python: 'Python', js: 'JavaScript', javascript: 'JavaScript',
  ts: 'TypeScript', typescript: 'TypeScript', html: 'HTML', css: 'CSS', json: 'JSON',
  java: 'Java', go: 'Go', golang: 'Go', rust: 'Rust', rs: 'Rust', sql: 'SQL',
  bash: 'Shell', sh: 'Shell', shell: 'Shell', md: 'Markdown', markdown: 'Markdown',
  yaml: 'YAML', yml: 'YAML', xml: 'XML', php: 'PHP', kt: 'Kotlin', swift: 'Swift',
};

export function esc(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* Render markdown to HTML string. Fenced blocks become .code-block markup with
 * data-copy attributes; the React layer wires copy buttons via event delegation. */
export function renderMarkdown(src, opts = {}) {
  const live = !!opts.liveFence;
  src = String(src || '').replace(/\r\n/g, '\n');
  const blocks = [];
  src = src.replace(/```([a-zA-Z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```/g, (m, lang, code) => {
    blocks.push({ lang: lang.toLowerCase(), code, live: false });
    return '\u0001' + (blocks.length - 1) + '\u0002';
  });
  const fenceStart = src.lastIndexOf('```');
  if (fenceStart >= 0 && live) {
    const after = src.slice(fenceStart + 3);
    const m = after.match(/^([a-zA-Z0-9_+-]*)[ \t]*\r?\n?([\s\S]*)$/);
    if (m && !/```/.test(after)) {
      blocks.push({ lang: m[1].toLowerCase(), code: m[2], live: true });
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
  src = src.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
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
      html += `<h${lvl} class="md-h md-h${lvl}">${m[2]}</h${lvl}>`;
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
  html = html.replace(/\u0003(\d+)\u0004/g, (m, i) => '<code class="md-inline">' + inlines[i] + '</code>');
  html = html.replace(/\u0001(\d+)\u0002/g, (m, i) => codeBlockHTML(blocks[Number(i)]));
  return html;
}

export function codeBlockHTML(b) {
  const lang = (b && b.lang) || '';
  const label = CODE_LANG_LABELS[lang] || (lang ? lang.toUpperCase() : '代码');
  const code = esc((b && b.code || '').replace(/\n$/, ''));
  const caret = b && b.live ? '<span class="stream-caret"></span>' : '';
  return `<div class="code-block${b && b.live ? ' live' : ''}">` +
    `<div class="code-head"><span class="code-lang">${esc(label)}</span>` +
    `<button type="button" class="code-copy" data-copy aria-label="复制代码" title="复制代码">复制</button></div>` +
    `<pre><code>${code}${caret}</code></pre></div>`;
}

export function plainForSpeech(src) {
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

export function fmtSize(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1024 / 1024).toFixed(2) + ' MB';
}

export function fileCardsHTML(files) {
  if (!Array.isArray(files) || !files.length) return '';
  const labels = { docx: 'DOCX', pptx: 'PPTX', xlsx: 'XLSX', md: 'MD', html: 'HTML', zip: 'ZIP',
    py: 'PY', js: 'JS', ts: 'TS', css: 'CSS', json: 'JSON', sql: 'SQL', sh: 'SH', txt: 'TXT',
    c: 'C', cpp: 'C++', java: 'JAVA', go: 'GO', rs: 'RS', yaml: 'YAML', xml: 'XML' };
  return '<div class="file-cards">' + files.map((f) => {
    const known = ['docx', 'pptx', 'xlsx', 'md', 'html', 'zip'].includes(f.type);
    const typ = known ? f.type : 'code';
    const ext = String(f.name || '').split('.').pop().toLowerCase();
    const label = labels[f.type] || labels[ext] || (ext ? ext.toUpperCase().slice(0, 4) : 'FILE');
    const sub = (f.title ? f.title + ' · ' : '') + fmtSize(f.size);
    return `<a class="file-card" href="${esc(f.url)}" download="${esc(f.name)}" target="_blank" rel="noopener">` +
      `<span class="file-icon ${typ}">${label}</span>` +
      `<span class="file-info"><span class="file-name">${esc(f.name)}</span><span class="file-sub">${esc(sub)}</span></span>` +
      `<span class="file-dl">下载</span></a>`;
  }).join('') + '</div>';
}

export function sourcesHTML(sources) {
  if (!Array.isArray(sources) || !sources.length) return '';
  const items = sources.map((s, i) => {
    let host = '';
    try { host = new URL(s.url).hostname.replace(/^www\./, ''); } catch (e) { host = s.url || ''; }
    return `<a class="source-card" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">` +
      `<span class="source-num">${i + 1}</span>` +
      `<span class="source-body"><span class="source-title">${esc(s.title || host || '来源')}</span>` +
      `<span class="source-url">${esc(host)}</span></span></a>`;
  }).join('');
  return `<div class="sources"><div class="sources-title">参考来源 · ${sources.length}</div>${items}</div>`;
}

export function attachmentsHTML(list) {
  if (!Array.isArray(list) || !list.length) return '';
  return '<div class="msg-images">' + list.map((a) => {
    if (!a || !a.url) return '';
    return `<button type="button" class="msg-image-btn" data-full="${esc(a.url)}" data-name="${esc(a.name || '图片')}" title="点击查看大图">` +
      `<img src="${esc(a.url)}" alt="${esc(a.name || '图片')}" loading="lazy"></button>`;
  }).join('') + '</div>';
}

export function statsMetaText(kind, stats, msg) {
  if (!stats) return '';
  if (kind === 'office') {
    const suffix = stats.file_type ? ' · ' + String(stats.file_type).toUpperCase() : '';
    if (stats.reused) return '已重新提供上一份文件' + suffix;
    if (stats.game_fallback) return '已使用内置验证版游戏引擎生成' + suffix;
    if (stats.recovered_from_code) return '已从模型代码块保存为 ' + String(stats.file_type || 'file').toUpperCase() + ' 文件';
    return '办公文档已生成 · 模型 ' + (stats.model || '') + suffix;
  }
  if (kind === 'search') return '联网搜索 · ' + (msg && msg.sources ? msg.sources.length : 0) + ' 个来源 · 模型 ' + (stats.model || '');
  if (kind === 'code' && ((stats.checked && stats.checked.length) || stats.repaired)) {
    return '代码已校验' + (stats.repaired ? '并自动修复' : '') +
      (stats.checked && stats.checked.length ? ' · ' + stats.checked.join('/') : '') + ' · 模型 ' + (stats.model || '');
  }
  return '';
}

export async function getJSON(url) {
  const r = await fetch(url, { cache: 'no-store' });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

/* ---- streaming chat over SSE ---- */
export function parseSSEBlock(block) {
  let event = 'message', dataLines = [];
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return null;
  try { return { event, data: JSON.parse(dataLines.join('\n')) }; } catch (e) { return null; }
}

export async function streamChat(body, onEvent) {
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
  const emitRest = (rest) => {
    const parsed = parseSSEBlock(rest.replace(/\r/g, ''));
    if (parsed) onEvent(parsed.event, parsed.data);
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const block = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      emitRest(block);
    }
  }
  if (buf.trim()) emitRest(buf);
}

export const SUGGESTIONS = [
  { tag: '办公', title: '季度工作总结', sub: '自动生成可下载 Word 文档',
    prompt: '请帮我做一份市场部2026年第四季度工作总结 Word 文档，包含工作概述、主要成果、存在问题和下季度计划。' },
  { tag: '联网', title: 'Layui 最新 CDN 引入', sub: '自动搜索并整理参考来源',
    prompt: 'Layui 最新版 CDN 怎么引入？请给出官方地址和示例。' },
  { tag: '网页', title: '贪吃蛇小游戏', sub: '生成可直接运行的 HTML 文件',
    prompt: '写一个简单的贪吃蛇游戏（html）' },
  { tag: '编程', title: 'Python 单词统计', sub: '自动给出思路与完整代码',
    prompt: '用 Python 写一个函数，统计字符串中每个单词出现的次数并按次数排序。' },
];
