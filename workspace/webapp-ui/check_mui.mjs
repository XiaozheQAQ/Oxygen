const BASE = 'http://127.0.0.1:9242';
const targets = await (await fetch(BASE + '/json')).json();
const page = targets.find(t => t.type === 'page');
if (!page) throw new Error('no page target');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
let seq = 0;
const pending = new Map();
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) pending.get(msg.id)(msg);
};
function call(method, params = {}) {
  const id = ++seq;
  return new Promise((resolve) => { pending.set(id, resolve); ws.send(JSON.stringify({ id, method, params })); });
}
async function evaluate(expression) {
  const res = await call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  if (res.result && res.result.exceptionDetails) throw new Error(JSON.stringify(res.result.exceptionDetails));
  return res.result && res.result.result ? res.result.result.value : undefined;
}
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const fs = await import('node:fs');

await call('Page.enable');
await call('Runtime.enable');

// Mock SpeechRecognition + speechSynthesis at document start
await call('Page.addScriptToEvaluateOnNewDocument', {
  source: `
    window.SpeechRecognition = window.webkitSpeechRecognition = class {
      constructor() { this.lang=''; this.interimResults=false; this.continuous=false; this.maxAlternatives=1; }
      start() { setTimeout(() => { if (this.onstart) this.onstart(); if (this.onresult) this.onresult({ results: [[{ transcript: '语音测试输入' }]] }); if (this.onend) this.onend(); }, 40); }
      stop() { if (this.onend) this.onend(); }
    };
    const fakeSynth = { speaking: false, pending: false, getVoices() { return [{ lang: 'zh-CN', name: 'Mock Xiaoxiao' }]; }, cancel() { this.speaking = false; }, speak(u) { this.speaking = true; setTimeout(() => { this.speaking = false; if (u.onend) u.onend(); }, 400); } };
    try { Object.defineProperty(window, 'speechSynthesis', { value: fakeSynth, configurable: true }); } catch (e) {}
    window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; } };
    window.prompt = () => 'test_note.md';
    window.confirm = () => true;
  `
});

await call('Page.navigate', { url: 'http://127.0.0.1:8765/' });
let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  ready = await evaluate(`!!(document.querySelector('#root') && document.querySelector('#root').children.length && window.document.querySelector('.MuiDrawer-root'))`);
  if (ready) break;
}
if (!ready) throw new Error('React app did not mount');
console.log('MOUNTED');

// Clean slate so the welcome screen is exercised; the previous session had history.
await evaluate(`fetch('/api/reset', { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}' }).then(r => r.json())`);
await call('Page.navigate', { url: 'http://127.0.0.1:8765/' });
await sleep(1200);

const boot = await evaluate(`(() => ({
  models: document.querySelectorAll('.MuiDrawer-root .MuiListItemButton-root').length,
  suggestions: document.querySelectorAll('.MuiCard-root').length,
  composer: !!document.querySelector('textarea'),
  appBar: !!document.querySelector('.MuiAppBar-root'),
}))()`);
console.log('BOOT', JSON.stringify(boot));
if (!boot.composer || !boot.appBar || boot.suggestions < 4) throw new Error('boot UI incomplete: ' + JSON.stringify(boot));

const shot0 = await call('Page.captureScreenshot', { format: 'png' });
fs.writeFileSync('F:/AI/training/Oxygen/workspace/tmp/ui_mui_welcome.png', Buffer.from(shot0.result.data, 'base64'));

// --- send a streaming message ---
await evaluate(`(() => {
  const ta = document.querySelector('textarea');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
  setter.call(ta, '用 Python 写一个函数 is_prime(n)，判断整数 n 是否为质数（n < 2 返回 False）。只输出完整的 Python 代码块。');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
})()`);
await sleep(100);
await evaluate(`(() => { const btns = Array.from(document.querySelectorAll('button')); const send = btns.find(b => b.getAttribute('aria-label') && b.getAttribute('aria-label').includes('发送') || (b.querySelector && b.querySelector('[data-testid="SendRoundedIcon"]'))); if (send) send.click(); else { const ta = document.querySelector('textarea'); ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); } })()`);

let streamed = null;
for (let i = 0; i < 240; i++) {
  await sleep(300);
  const st = await evaluate(`(() => {
    const bodies = Array.from(document.querySelectorAll('.md-body'));
    const last = bodies[bodies.length - 1];
    const codeBlock = last ? last.querySelector('.code-block') : null;
    const caret = document.querySelector('.stream-caret');
    const progress = document.querySelector('.MuiLinearProgress-root');
    return {
      hasReply: !!last,
      codeBlock: !!codeBlock,
      lang: codeBlock && codeBlock.querySelector('.code-lang') ? codeBlock.querySelector('.code-lang').textContent : '',
      caret: !!caret,
      progress: !!progress,
      copyBtn: codeBlock && codeBlock.querySelector('.code-copy') ? true : false,
    };
  })()`);
  streamed = st;
  if (st.hasReply && st.codeBlock && st.copyBtn && !st.caret && !st.progress) break;
  if (i === 239) {
    const dump = await evaluate(`(() => ({
      msgs: (window.__msgs || []).map(m => ({ role: m.role, streaming: !!m.streaming, len: (m.text || m.content || '').length, head: (m.text || m.content || '').slice(0, 80) })),
      bodies: Array.from(document.querySelectorAll('.md-body')).map(b => b.innerHTML.slice(0, 150)),
      alerts: Array.from(document.querySelectorAll('.MuiAlert-message')).map(x => x.textContent),
    }))()`);
    console.log('DUMP', JSON.stringify(dump, null, 1));
    throw new Error('stream timeout');
  }
}
console.log('STREAM', JSON.stringify(streamed));
if (!streamed.codeBlock || streamed.lang !== 'Python') throw new Error('code block render wrong: ' + JSON.stringify(streamed));
const inputCleared = await evaluate(`document.querySelector('textarea').value`);
console.log('INPUT_CLEARED', JSON.stringify(inputCleared));
if (inputCleared !== '') throw new Error('composer was not cleared after send: ' + JSON.stringify(inputCleared));

// copy button works (headless may deny clipboard; accept either feedback path)
await evaluate(`document.querySelector('.code-copy').click()`);
await sleep(300);
const copyState = await evaluate(`(() => ({
  label: document.querySelector('.code-copy').textContent,
  alert: (document.querySelector('.MuiAlert-message')||{}).textContent || '',
}))()`);
console.log('COPY_STATE', JSON.stringify(copyState));
if (copyState.label !== '已复制' && !copyState.alert.includes('复制')) throw new Error('copy handler did not run: ' + JSON.stringify(copyState));

const shot1 = await call('Page.captureScreenshot', { format: 'png' });
fs.writeFileSync('F:/AI/training/Oxygen/workspace/tmp/ui_mui_code.png', Buffer.from(shot1.result.data, 'base64'));

// --- upload image via hidden input ---
const doc = await call('DOM.getDocument', { depth: -1 });
const nodeRes = await call('DOM.querySelector', { nodeId: doc.result.root.nodeId, selector: 'input[type=file][accept*=image]' });
if (!nodeRes.result || !nodeRes.result.nodeId) throw new Error('file input not found');
await call('DOM.setFileInputFiles', { files: ['F:/AI/training/Oxygen/workspace/tmp/mm_ui_test.png'], nodeId: nodeRes.result.nodeId });
let tray = null;
for (let i = 0; i < 60; i++) {
  await sleep(250);
  tray = await evaluate(`(() => {
    const imgs = Array.from(document.querySelectorAll('.MuiBox-root img')).filter(i => (i.src||'').includes('/api/uploads/'));
    const chips = Array.from(document.querySelectorAll('.MuiChip-label')).map(x=>x.textContent);
    return { uploaded: imgs.length, chips: chips.filter(c => c.includes('行') || c === '失败' || c === '就绪' || c === '识别中') };
  })()`);
  if (tray.uploaded > 0 && tray.chips.some(c => c.includes('行') || c === '就绪' || c === '失败')) break;
}
console.log('TRAY', JSON.stringify(tray));
if (!tray.uploaded) throw new Error('upload tray missing');

// --- send image question ---
await evaluate(`(() => {
  const ta = document.querySelector('textarea');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
  setter.call(ta, '图片里的订单金额是多少元？只回答数字。');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
})()`);
let mmFinal = null;
for (let i = 0; i < 240; i++) {
  await sleep(300);
  const busy = await evaluate(`!!document.querySelector('.MuiLinearProgress-root')`);
  if (busy) continue;
  mmFinal = await evaluate(`(() => {
    const bubbles = Array.from(document.querySelectorAll('.MuiBox-root')).filter(b => b.className && String(b.className).includes('MuiBox-root') && b.querySelector && b.querySelector('.msg-images'));
    const userImgs = document.querySelectorAll('.msg-images img').length;
    const bodies = Array.from(document.querySelectorAll('.md-body'));
    const last = bodies[bodies.length - 1];
    const speak = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('朗读'));
    return { userImgs, lastText: last ? last.textContent.slice(0, 80) : '', speak: !!speak };
  })()`);
  if (mmFinal.userImgs > 0 && mmFinal.lastText) break;
  if (i === 239) throw new Error('mm timeout');
}
console.log('MM', JSON.stringify(mmFinal));
if (!mmFinal.userImgs || !mmFinal.speak) throw new Error('mm render incomplete');
if (!mmFinal.lastText.includes('1280')) throw new Error('mm answer wrong: ' + mmFinal.lastText);

// avatar-to-bubble gap must be visible in both directions
const gaps = await evaluate(`(() => {
  function gapOf(sel) {
    const row = document.querySelector(sel);
    if (!row || row.children.length < 2) return null;
    const a = row.children[0].getBoundingClientRect();
    const b = row.children[1].getBoundingClientRect();
    return sel.includes('user') ? Math.round(a.left - b.right) : Math.round(b.left - a.right);
  }
  return { user: gapOf('.msg-row.user'), assistant: gapOf('.msg-row.assistant') };
})()`);
console.log('AVATAR_GAP', JSON.stringify(gaps));
if (gaps.user === null || gaps.assistant === null) throw new Error('message rows not found');
if (gaps.user < 8 || gaps.assistant < 8) throw new Error('avatar gap too small: ' + JSON.stringify(gaps));

// --- voice input (mock) ---
await evaluate(`(() => { const btns = Array.from(document.querySelectorAll('button')); const mic = btns.find(b => (b.getAttribute('aria-label')||'').includes('语音输入')); if (mic) mic.click(); })()`);
await sleep(350);
const voice = await evaluate(`document.querySelector('textarea').value`);
console.log('VOICE', JSON.stringify(voice));
if (!voice.includes('语音测试输入')) throw new Error('voice input failed: ' + voice);

// --- lightbox ---
await evaluate(`(() => { const img = document.querySelector('.msg-image-btn'); if (img) img.click(); })()`);
await sleep(250);
const lbOpen = await evaluate(`!!document.querySelector('.MuiDialog-root')`);
console.log('LIGHTBOX', lbOpen);
if (!lbOpen) throw new Error('lightbox did not open');
await evaluate(`(() => { const d = document.querySelector('.MuiDialog-root'); d.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true})); const btn = d.querySelector('button[aria-label*="lose"], .MuiIconButton-root'); if (btn) btn.click(); })()`);
await sleep(200);
const lbClosed = await evaluate(`!document.querySelector('.MuiDialog-root')`);
if (!lbClosed) throw new Error('lightbox did not close');

const shot2 = await call('Page.captureScreenshot', { format: 'png' });
fs.writeFileSync('F:/AI/training/Oxygen/workspace/tmp/ui_mui_chat.png', Buffer.from(shot2.result.data, 'base64'));

// --- work panel: Monaco editor, create/save file, context menu ---
await evaluate(`(() => { const btns = Array.from(document.querySelectorAll('button')); const t = btns.find(b => (b.getAttribute('aria-label')||'').includes('本地文件') || (b.title||'').includes('本地文件')); if (t) t.click(); })()`);
await sleep(1400); // allow lazy monaco chunk to load
const work = await evaluate(`(() => {
  const ed = document.querySelector('.monaco-editor');
  const r = ed ? ed.getBoundingClientRect() : { height: 0, width: 0 };
  return { rows: document.querySelectorAll('.MuiListItemButton-root').length,
           editor: !!ed, editorH: Math.round(r.height), editorW: Math.round(r.width),
           path: Array.from(document.querySelectorAll('.MuiTypography-root')).map(x=>x.textContent).find(t=>t && t.startsWith('/')) || '' };
})()`);
console.log('WORK', JSON.stringify(work));
if (!work.editor || work.editorH < 150 || work.editorW < 300) throw new Error('monaco editor missing or collapsed: ' + JSON.stringify(work));

// create a new file via mocked prompt, type into monaco, save
evaluate(`(() => { const btns = Array.from(document.querySelectorAll('button')); const t = btns.find(b => b.textContent.includes('新建文件')); t.click(); })()`);
await sleep(300);
await evaluate(`(() => {
  const model = window.monacoDebug && window.monacoDebug.editor ? window.monacoDebug.editor.getModel() : null;
  if (model) model.setValue('<h1>hello</h1>');
})()`);
await sleep(200);
await evaluate(`(() => { const btns = Array.from(document.querySelectorAll('button')); const t = btns.find(b => b.textContent.trim() === '保存'); t.click(); })()`);
await sleep(700);
const saved = await evaluate(`(() => ({ rows: document.querySelectorAll('.MuiListItemButton-root').length, hasNote: Array.from(document.querySelectorAll('.MuiTypography-root')).some(x => (x.textContent||'').includes('test_note.md')), status: (document.querySelectorAll('.MuiTypography-caption')[0]||{}).textContent || '' }))()`);
console.log('SAVED', JSON.stringify(saved));
if (!saved.hasNote && saved.rows < 6) throw new Error('file not saved/listed: ' + JSON.stringify(saved));

// right-click context menu on editor
evaluate(`(() => { const host = document.querySelector('.monaco-host'); host.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 900, clientY: 450 })); })()`);
await sleep(250);
const menu = await evaluate(`(() => ({ open: !!document.querySelector('.ctx-menu'), labels: Array.from(document.querySelectorAll('.ctx-menu .MuiBox-root')).filter(x=>x.textContent && !x.className.includes('Divider')).map(x=>x.textContent) }))()`);
console.log('CTX_MENU', JSON.stringify(menu));
if (!menu.open || !menu.labels.some(l => l.includes('格式化文档'))) throw new Error('context menu missing: ' + JSON.stringify(menu));
await evaluate(`document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);
await sleep(150);
const menuClosed = await evaluate(`!document.querySelector('.ctx-menu')`);
if (!menuClosed) throw new Error('context menu did not close');
const shot3 = await call('Page.captureScreenshot', { format: 'png' });
fs.writeFileSync('F:/AI/training/Oxygen/workspace/tmp/ui_mui_work.png', Buffer.from(shot3.result.data, 'base64'));

console.log('MUI_UI_OK');
ws.close();
