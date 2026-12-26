import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  AppBar, Toolbar, Box, Drawer, List, ListItem, ListItemButton, ListItemIcon, ListItemText,
  Typography, IconButton, Button, Chip, TextField, InputAdornment, Tooltip, Snackbar, Alert,
  Dialog, DialogContent, Divider, Avatar, LinearProgress, Stack, Card, CardActionArea,
  CardContent, CircularProgress, Fade, Collapse,
} from '@mui/material';
import SendRoundedIcon from '@mui/icons-material/SendRounded';
import MicIcon from '@mui/icons-material/Mic';
import ImageOutlinedIcon from '@mui/icons-material/ImageOutlined';
import AddRoundedIcon from '@mui/icons-material/AddRounded';
import FolderOpenRoundedIcon from '@mui/icons-material/FolderOpenRounded';
import ForumRoundedIcon from '@mui/icons-material/ForumRounded';
import CheckRoundedIcon from '@mui/icons-material/CheckRounded';
import DeleteSweepRoundedIcon from '@mui/icons-material/DeleteSweepRounded';
import RefreshRoundedIcon from '@mui/icons-material/RefreshRounded';
import NoteAddOutlinedIcon from '@mui/icons-material/NoteAddOutlined';
import CreateNewFolderOutlinedIcon from '@mui/icons-material/CreateNewFolderOutlined';
import SaveRoundedIcon from '@mui/icons-material/SaveRounded';
import DownloadRoundedIcon from '@mui/icons-material/DownloadRounded';
import ArrowUpwardRoundedIcon from '@mui/icons-material/ArrowUpwardRounded';
import ArrowBackRoundedIcon from '@mui/icons-material/ArrowBackRounded';
import DescriptionOutlinedIcon from '@mui/icons-material/DescriptionOutlined';
import FolderOutlinedIcon from '@mui/icons-material/FolderOutlined';
import VolumeUpRoundedIcon from '@mui/icons-material/VolumeUpRounded';
import StopRoundedIcon from '@mui/icons-material/StopRounded';
import CloseRoundedIcon from '@mui/icons-material/CloseRounded';
import ExpandMoreRoundedIcon from '@mui/icons-material/ExpandMoreRounded';
import SmartToyRoundedIcon from '@mui/icons-material/SmartToyRounded';
import AutoFixHighRoundedIcon from '@mui/icons-material/AutoFixHighRounded';
import ContentCopyRoundedIcon from '@mui/icons-material/ContentCopyRounded';
import WrapTextRoundedIcon from '@mui/icons-material/WrapTextRounded';
import OpenInNewRoundedIcon from '@mui/icons-material/OpenInNewRounded';

const MonacoFileEditor = React.lazy(() => import('./MonacoFileEditor.jsx'));

import {
  getJSON, streamChat, renderMarkdown, plainForSpeech, fmtSize,
  fileCardsHTML, sourcesHTML, attachmentsHTML, statsMetaText, SUGGESTIONS,
} from './lib.js';
import './styles.css';

const MAX_ATTACH = 4;
const MAX_IMAGE_BYTES = 12 * 1024 * 1024;

function statusColor(kind) {
  if (kind === 'ok') return '#1e8e3e';
  if (kind === 'busy') return '#b06000';
  if (kind === 'err') return '#c5221f';
  return '#9aa7bb';
}

function Avatar2({ role }) {
  return (
    <Avatar
      sx={{
        width: 30, height: 30, fontSize: 12.5, fontWeight: 700, flexShrink: 0,
        bgcolor: role === 'user' ? 'primary.main' : '#e8f0fe',
        color: role === 'user' ? '#fff' : '#0b57d0',
      }}
    >
      {role === 'user' ? '你' : 'O'}
    </Avatar>
  );
}

function MarkdownHtml({ text, live, onBubbleClick, center }) {
  const html = renderMarkdown(text, { liveFence: live });
  return (
    <Box
      className={'md-body' + (center ? ' md-center' : '')}
      onClick={onBubbleClick}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

export default function App() {
  /* ---------------- core state ---------------- */
  const [models, setModels] = useState([]);
  const [current, setCurrent] = useState('');
  const [ready, setReady] = useState(false);
  const [connError, setConnError] = useState('');
  const [llmPort, setLlmPort] = useState('');
  const [ctx, setCtx] = useState(0);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState('auto'); // 'auto' | 'work'
  const [msgs, setMsgs] = useState([]);
  const [input, setInput] = useState('');
  const [atts, setAtts] = useState([]);
  const [toastState, setToastState] = useState(null);
  const [lightbox, setLightbox] = useState(null);
  const [speakingId, setSpeakingId] = useState(null);
  const [listening, setListening] = useState(false);
  const [status, setStatus] = useState({ kind: '', text: '正在连接模型...' });

  /* ---------------- work panel state ---------------- */
  const [workRoot, setWorkRoot] = useState('');
  const [workProject, setWorkProject] = useState(true);
  const [workPath, setWorkPath] = useState('');
  const [workParent, setWorkParent] = useState('');
  const [workEntries, setWorkEntries] = useState([]);
  const [editorPath, setEditorPath] = useState('');
  const [editorExists, setEditorExists] = useState(false);
  const [editorValue, setEditorValue] = useState('');
  const [editorEditable, setEditorEditable] = useState(true);
  const [editorSize, setEditorSize] = useState(0);
  const [editorStatus, setEditorStatus] = useState({ text: '', kind: '' });
  const [editorDirty, setEditorDirty] = useState(false);
  const [editorFontSize, setEditorFontSize] = useState(13);
  const [editorWordWrap, setEditorWordWrap] = useState('off');
  const [editorMenu, setEditorMenu] = useState(null);
  const [fileMenu, setFileMenu] = useState(null);

  /* ---------------- refs ---------------- */
  const chatScrollRef = useRef(null);
  const inputRef = useRef(null);
  const fileInputRef = useRef(null);
  const recRef = useRef(null);
  const speakingRef = useRef(null);
  const busyRef = useRef(false);
  const accRef = useRef('');
  const rafRef = useRef(0);
  const finalizedRef = useRef(false);
  const toastTimerRef = useRef(null);
  const voiceBaseRef = useRef('');
  const composerWrapRef = useRef(null);
  const workEditorRef = useRef(null);

  const busyRefSync = (v) => { busyRef.current = v; setBusy(v); };

  const showToast = useCallback((text, ms = 2800) => {
    clearTimeout(toastTimerRef.current);
    setToastState({ text, id: Date.now() });
    toastTimerRef.current = setTimeout(() => setToastState(null), ms);
  }, []);

  const scrollBottom = useCallback((force = true) => {
    const el = chatScrollRef.current;
    if (el && force !== false) el.scrollTop = el.scrollHeight;
  }, []);

  const scheduleScroll = useCallback(() => {
    requestAnimationFrame(() => scrollBottom());
  }, [scrollBottom]);

  /* ---------------- state apply / boot ---------------- */
  const normalizeHistory = useCallback((list) => (list || []).map((m, i) => ({
    ...m,
    id: m.id || ('h' + i + '_' + (m.role || 'x') + '_' + i),
    text: m.role === 'assistant' ? (m.content || '') : undefined,
    isError: m.kind === 'error',
  })), []);

  const applyState = useCallback((st) => {
    if (!st) return;
    setModels(st.models || []);
    setCurrent(st.current || '');
    setReady(!!st.ready);
    setConnError(st.error || '');
    setLlmPort(st.llm_port || '');
    setCtx(st.context || 0);
    setWorkRoot(st.work_root || '');
    setWorkProject(st.work_project !== false);
    if (busyRef.current) return;
    if (st.ready) setStatus({ kind: 'ok', text: '模型已就绪 · 端口 ' + (st.llm_port || '?') });
    else if (st.error) setStatus({ kind: 'err', text: '模型启动失败' });
    else setStatus({ kind: '', text: '模型加载中...' });
  }, []);

  const refreshHistoryQuiet = useCallback(async () => {
    try {
      const data = await getJSON('/api/history');
      setMsgs(normalizeHistory(data.messages || []));
    } catch (e) { /* keep DOM */ }
  }, [normalizeHistory]);

  useEffect(() => {
    (async () => {
      try {
        const st = await getJSON('/api/state');
        applyState(st);
      } catch (e) {
        setStatus({ kind: 'err', text: '无法连接本地服务' });
      }
      try {
        const h = await getJSON('/api/history');
        setMsgs(normalizeHistory(h.messages || []));
      } catch (e) { /* ignore */ }
    })();
  }, [applyState, normalizeHistory]);

  useEffect(() => { scrollBottom(); }, [msgs.length, scrollBottom]);

  // debug hook (harmless in production): expose message state for e2e probing
  useEffect(() => { window.__msgs = msgs; }, [msgs]);

  /* ---------------- model switching ---------------- */
  const selectModel = useCallback(async (key) => {
    if (busyRef.current) { showToast('正在生成回复，请稍后再切换模型'); return; }
    if (!key || key === current) return;
    const target = models.find((m) => m.key === key);
    setStatus({ kind: 'busy', text: '正在切换模型...' });
    try {
      const r = await fetch('/api/model', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key }),
      });
      const data = await r.json();
      if (!r.ok || !data.ok) {
        if (data.state) applyState(data.state);
        throw new Error(data.error || '切换失败');
      }
      applyState(data.state);
      showToast('已切换模型：' + (target ? target.name : key));
    } catch (e) {
      showToast('模型切换失败：' + e.message, 4200);
      try { applyState(await getJSON('/api/state')); } catch (e2) {}
    }
  }, [current, models, applyState, showToast]);

  /* ---------------- reset ---------------- */
  const resetConversation = useCallback(async () => {
    if (busyRef.current) { showToast('正在生成中，请稍候'); return; }
    try {
      const r = await fetch('/api/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || 'HTTP ' + r.status);
      setMsgs([]);
      applyState(j.state);
      setMode('auto');
      setInput('');
      showToast('已开始新对话，记忆已清空');
    } catch (e) {
      showToast('清空失败：' + e.message);
    }
  }, [applyState, showToast]);

  /* ---------------- attachments ---------------- */
  const clearAtts = useCallback(() => {
    setAtts((list) => {
      for (const a of list) if (a.preview && String(a.preview).startsWith('blob:')) {
        try { URL.revokeObjectURL(a.preview); } catch (e) {}
      }
      return [];
    });
  }, []);

  const removeAttachment = useCallback((key) => {
    setAtts((list) => {
      const a = list.find((x) => x.key === key);
      if (a && a.preview && String(a.preview).startsWith('blob:')) {
        try { URL.revokeObjectURL(a.preview); } catch (e) {}
      }
      return list.filter((x) => x.key !== key);
    });
  }, []);

  const uploadImage = useCallback(async (file, key) => {
    const done = (patch) => setAtts((list) => list.map((a) => (a.key === key ? { ...a, ...patch } : a)));
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const r = new FileReader();
        r.onload = () => resolve(String(r.result || ''));
        r.onerror = () => reject(new Error('读取图片失败'));
        r.readAsDataURL(file);
      });
      const resp = await fetch('/api/uploads', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: file.name || '图片', data_url: dataUrl }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || !data.ok) throw new Error(data.error || '上传失败');
      done({
        id: data.item.id, meta: data.item, status: 'ready',
        preview: data.item.url, revoked: true,
      });
    } catch (e) {
      done({ status: 'error', error: e.message || '识别失败' });
      showToast('图片识别失败：' + (e.message || '识别失败'), 3600);
    }
  }, [showToast]);

  const addImageFiles = useCallback((fileList) => {
    const files = Array.from(fileList || []).filter((f) => f && /^image\//i.test(f.type || ''));
    if (!files.length) { showToast('请选择图片文件（PNG / JPG / WEBP / GIF / BMP）'); return; }
    setAtts((list) => {
      const next = [...list];
      let added = 0;
      for (const file of files) {
        if (next.length >= MAX_ATTACH) { showToast('最多同时上传 ' + MAX_ATTACH + ' 张图片'); break; }
        if (file.size > MAX_IMAGE_BYTES) { showToast('单张图片不能超过 12 MB：' + file.name); continue; }
        next.push({
          key: 'att_' + Date.now() + '_' + Math.random().toString(36).slice(2, 7),
          name: file.name || '图片', preview: URL.createObjectURL(file),
          status: 'analyzing', id: '', meta: null, error: '',
        });
        added += 1;
        void uploadImage(file, next[next.length - 1].key);
      }
      return next;
    });
  }, [showToast, uploadImage]);

  /* ---------------- voice input ---------------- */
  const stopListening = useCallback(() => {
    if (recRef.current) { try { recRef.current.stop(); } catch (e) {} }
  }, []);

  const toggleMic = useCallback(() => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { showToast('当前浏览器不支持语音识别，请使用 Chrome 或 Edge'); return; }
    if (listening && recRef.current) { stopListening(); return; }
    try {
      const rec = new SR();
      rec.lang = 'zh-CN';
      rec.interimResults = true;
      rec.continuous = false;
      rec.maxAlternatives = 1;
      voiceBaseRef.current = input ? (input.replace(/\s+$/, '') + ' ') : '';
      rec.onstart = () => setListening(true);
      rec.onresult = (event) => {
        let transcript = '';
        for (let i = 0; i < event.results.length; i++) transcript += event.results[i][0].transcript;
        setInput((voiceBaseRef.current + transcript).trimStart());
      };
      rec.onerror = (event) => {
        const code = event && event.error;
        if (code !== 'aborted') {
          const msg = code === 'not-allowed' ? '麦克风权限被拒绝，请在浏览器地址栏允许麦克风'
            : code === 'no-speech' ? '没有听到语音，请再试一次' : '语音识别失败';
          showToast(msg);
        }
      };
      rec.onend = () => { setListening(false); recRef.current = null; };
      recRef.current = rec;
      rec.start();
      showToast('正在聆听，请说话...', 1800);
    } catch (e) {
      showToast('无法启动语音输入：' + (e.message || '请检查麦克风'));
    }
  }, [listening, input, showToast, stopListening]);

  useEffect(() => () => { if (recRef.current) { try { recRef.current.stop(); } catch (e) {} } }, []);

  /* ---------------- read aloud ---------------- */
  const resetSpeakBtn = useCallback(() => {
    if (speakingRef.current) {
      window.speechSynthesis && window.speechSynthesis.cancel();
      speakingRef.current = null;
      setSpeakingId(null);
    }
  }, []);

  const toggleSpeak = useCallback((id, text) => {
    if (!('speechSynthesis' in window) || typeof window.SpeechSynthesisUtterance === 'undefined') {
      showToast('当前浏览器不支持语音朗读');
      return;
    }
    const synth = window.speechSynthesis;
    if (speakingRef.current && speakingRef.current.id === id && (synth.speaking || synth.pending)) {
      synth.cancel();
      speakingRef.current = null;
      setSpeakingId(null);
      return;
    }
    if (speakingRef.current && speakingRef.current.id !== id) {
      synth.cancel();
      speakingRef.current = null;
      setSpeakingId(null);
    }
    const plain = plainForSpeech(text);
    if (!plain) { showToast('没有可朗读的内容'); return; }
    synth.cancel();
    const u = new window.SpeechSynthesisUtterance(plain);
    u.lang = 'zh-CN';
    u.rate = 1.05;
    try {
      const voices = synth.getVoices ? synth.getVoices() : [];
      const zh = voices.find((v) => /^zh([-_]|$)/i.test(v.lang || '') && /xiaoxiao|yunxi|huihui|yaoyao|microsoft/i.test(v.name || ''))
        || voices.find((v) => /^zh([-_]|$)/i.test(v.lang || ''));
      if (zh) u.voice = zh;
    } catch (e) {}
    u.onend = () => { speakingRef.current = null; setSpeakingId(null); };
    u.onerror = u.onend;
    speakingRef.current = { id, utter: u };
    setSpeakingId(id);
    synth.speak(u);
  }, [showToast]);

  /* ---------------- copy code ---------------- */
  const copyCodeText = useCallback(async (text, btn) => {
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
      btn.textContent = '已复制';
      setTimeout(() => { btn.classList.remove('copied'); btn.textContent = '复制'; }, 1500);
    }
    showToast(ok ? '代码已复制' : '复制失败，请手动选择复制');
  }, [showToast]);

  const onBubbleClick = useCallback((e) => {
    const copyBtn = e.target.closest && e.target.closest('.code-copy');
    if (copyBtn) {
      const block = copyBtn.closest('.code-block');
      const code = block && block.querySelector('code');
      if (code) copyCodeText(code.textContent.replace(/\n$/, ''), copyBtn);
      return;
    }
    const img = e.target.closest && e.target.closest('.msg-image-btn');
    if (img) setLightbox({ url: img.dataset.full || '', name: img.dataset.name || '图片' });
  }, [copyCodeText]);

  /* ---------------- send ---------------- */
  const buildMeta = (doneMsg, finalEvent) => {
    if (!doneMsg || !finalEvent || !finalEvent.stats) return '';
    return statsMetaText(doneMsg.kind, finalEvent.stats, doneMsg);
  };

  const sendMessage = useCallback(async (promptOverride) => {
    if (busyRef.current) return;
    const text = (typeof promptOverride === 'string' ? promptOverride : input).trim();
    if (atts.some((a) => a.status === 'analyzing')) { showToast('图片正在识别中，请稍候...'); return; }
    const readyAtts = atts.filter((a) => a.status === 'ready' && a.meta);
    if (!text && !readyAtts.length) return;
    if (!ready) { showToast('模型尚未就绪：' + (connError || '请稍候')); return; }
    const wireText = text || '请识别并说明图片内容。';
    const attMetas = readyAtts.map((a) => a.meta);
    clearAtts();
    setInput('');
    voiceBaseRef.current = '';

    const asstId = 'a' + Date.now();
    setMsgs((m) => [
      ...m,
      { id: 'u' + Date.now(), role: 'user', content: wireText, attachments: attMetas },
      { id: asstId, role: 'assistant', streaming: true, text: '', phase: '正在理解需求...', files: [], sources: [] },
    ]);

    busyRefSync(true);
    accRef.current = '';
    finalizedRef.current = false;
    let finalEvent = null;
    let errorMsg = '';
    let gotDelta = false;
    let lastProgress = 0;

    const paint = () => {
      setMsgs((m) => m.map((x) => (x.id === asstId && x.streaming ? { ...x, text: accRef.current, phase: null } : x)));
      scheduleScroll();
    };
    const throttledPaint = () => {
      if (rafRef.current || finalizedRef.current) return;
      rafRef.current = requestAnimationFrame(() => {
        rafRef.current = 0;
        if (!finalizedRef.current) paint();
      });
    };
    const setPhase = (phase) => setMsgs((m) => m.map((x) => (x.id === asstId && x.streaming && !x.text ? { ...x, phase } : x)));

    const onEvent = (event, data) => {
      if (event === 'meta') {
        const actual = data && data.mode;
        if (actual === 'office') setPhase('正在理解需求并准备文件...');
        else if (actual === 'search') setPhase('正在联网搜索...');
        else if (actual === 'code') setPhase('正在编写并校验代码...');
      } else if (event === 'replace') {
        gotDelta = true;
        accRef.current = (data && data.text) || '';
        throttledPaint();
      } else if (event === 'status') {
        if (!gotDelta && data && data.text) setPhase(data.text);
      } else if (event === 'progress') {
        if (!gotDelta && data && data.chars) {
          const now = Date.now();
          if (now - lastProgress > 120) {
            lastProgress = now;
            setPhase('正在生成办公文档... 已生成 ' + data.chars + ' 字');
          }
        }
      } else if (event === 'delta') {
        const piece = (data && data.text) || '';
        if (!piece) return;
        gotDelta = true;
        accRef.current += piece;
        throttledPaint();
      } else if (event === 'error') {
        errorMsg = (data && data.message) || '生成失败';
      } else if (event === 'done') {
        finalEvent = data || {};
      }
    };

    try {
      await streamChat({ message: wireText, mode: 'auto', attachments: attMetas.map((a) => a.id) }, onEvent);
    } catch (e) {
      errorMsg = errorMsg || e.message || '请求失败';
    }

    finalizedRef.current = true;
    if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = 0; }
    const doneMsg = finalEvent && finalEvent.message ? finalEvent.message : null;
    let finalContent = doneMsg && typeof doneMsg.content === 'string' ? doneMsg.content : accRef.current;
    const isError = !!(doneMsg && doneMsg.kind === 'error') || (!doneMsg && !!errorMsg);
    if (!finalContent && errorMsg) finalContent = '生成失败：' + errorMsg;
    if (!finalContent) finalContent = '未收到有效回复，请重试。';
    setMsgs((m) => m.map((x) => (x.id === asstId ? {
      ...x,
      streaming: false,
      text: finalContent,
      files: (doneMsg && doneMsg.files) || [],
      sources: (doneMsg && doneMsg.sources) || [],
      kind: doneMsg ? doneMsg.kind : undefined,
      isError,
      meta: buildMeta(doneMsg, finalEvent),
      rawSnippet: doneMsg && doneMsg.raw_snippet ? doneMsg.raw_snippet : null,
    } : x)));
    scrollBottom();
    busyRefSync(false);
    if (isError && errorMsg) showToast('生成失败：' + errorMsg, 4200);
    void refreshHistoryQuiet();
  }, [input, atts, ready, connError, clearAtts, scheduleScroll, scrollBottom, refreshHistoryQuiet, showToast]);

  /* ---------------- work panel ---------------- */
  const workPathJoin = (dir, name) => {
    const base = (!dir || dir === '.' || dir === '/') ? '' : String(dir).replace(/\/$/, '') + '/';
    return base + name;
  };

  const loadWork = useCallback(async (path) => {
    const p = path == null ? (workPath || '') : path;
    try {
      const data = await getJSON('/api/work/list?path=' + encodeURIComponent(p || ''));
      setWorkPath(data.path || '.');
      setWorkParent(data.parent || '');
      setWorkEntries(data.entries || []);
      setWorkRoot(data.root || workRoot);
    } catch (e) {
      showToast('目录读取失败: ' + e.message, 4200);
    }
  }, [workPath, workRoot, showToast]);

  useEffect(() => {
    if (mode === 'work') void loadWork('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  const openWork = useCallback(async (path) => {
    try {
      const data = await getJSON('/api/work/read?path=' + encodeURIComponent(path));
      setEditorPath(data.path);
      setEditorExists(true);
      setEditorDirty(false);
      setEditorValue(data.content || '');
      setEditorSize(data.size || 0);
      setEditorEditable(!!data.editable);
      setEditorStatus({ text: data.editable ? '已读取, 修改后点击保存.' : '该文件类型不支持在线编辑, 仅可查看和下载.', kind: data.editable ? '' : 'err' });
    } catch (e) {
      showToast('文件读取失败: ' + e.message, 4200);
    }
  }, [showToast]);

  const saveWork = useCallback(async () => {
    if (!editorPath) { showToast('请先打开或新建文件'); return; }
    if (editorExists && !window.confirm('文件已存在, 覆盖前会自动生成 .bak 备份. 确认保存?')) return;
    if (!workProject && !window.confirm('当前目录在项目外, 确认写入该文件?')) return;
    try {
      const r = await fetch('/api/work/write', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: editorPath, content: editorValue, overwrite: !!editorExists, confirm: true }),
      });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || '保存失败');
      setEditorExists(true);
      setEditorDirty(false);
      setEditorSize(j.file.size || 0);
      setEditorStatus({ text: '已保存' + (j.file.backup ? ', 备份: ' + j.file.backup : ''), kind: 'ok' });
      await loadWork(workPath);
    } catch (e) {
      setEditorStatus({ text: '保存失败: ' + e.message, kind: 'err' });
      showToast('保存失败: ' + e.message, 4200);
    }
  }, [editorPath, editorExists, editorValue, workProject, workPath, loadWork, showToast]);

  const newWorkFile = useCallback(() => {
    const name = window.prompt('新文件名, 例如 notes.md');
    if (!name) return;
    setEditorPath(workPathJoin(workPath === '.' ? '' : workPath, name.trim()));
    setEditorExists(false);
    setEditorDirty(true);
    setEditorValue('');
    setEditorEditable(true);
    setEditorSize(0);
    setEditorStatus({ text: '新文件尚未保存, 写入内容后点击保存.', kind: '' });
  }, [workPath]);

  const newWorkDir = useCallback(async () => {
    const name = window.prompt('新目录名');
    if (!name) return;
    try {
      const r = await fetch('/api/work/mkdir', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: workPathJoin(workPath === '.' ? '' : workPath, name.trim()) }),
      });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || '创建失败');
      showToast('目录已创建: ' + j.dir.path);
      await loadWork(workPath);
    } catch (e) { showToast('创建目录失败: ' + e.message, 4200); }
  }, [workPath, loadWork, showToast]);

  const changeWorkRoot = useCallback(async () => {
    const p = window.prompt('输入要操作的工作目录绝对路径');
    if (!p) return;
    try {
      const r = await fetch('/api/work/root', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: p, confirm: false }),
      });
      const j = await r.json();
      if (r.ok && j.ok) {
        applyState(j.state);
        setWorkPath('');
        await loadWork('');
        showToast('工作目录已切换');
        return;
      }
      if (j.error && j.error.indexOf('确认') >= 0) {
        if (!window.confirm('该目录不在项目内. 只提供列目录, 读取, 新建和带备份的覆盖保存, 不提供删除. 确认使用?')) return;
        const r2 = await fetch('/api/work/root', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: p, confirm: true }),
        });
        const j2 = await r2.json();
        if (!r2.ok || !j2.ok) throw new Error(j2.error || '切换失败');
        applyState(j2.state);
        setWorkPath('');
        await loadWork('');
        showToast('工作目录已切换');
        return;
      }
      throw new Error(j.error || '切换失败');
    } catch (e) {
      showToast('切换失败: ' + e.message, 4200);
    }
  }, [applyState, loadWork, showToast]);

  /* ---------------- editor & file context menus ---------------- */
  const workDownload = useCallback((path) => {
    const a = document.createElement('a');
    a.href = '/api/work/download?path=' + encodeURIComponent(path);
    a.download = String(path || '').split('/').pop() || 'file';
    document.body.appendChild(a);
    a.click();
    a.remove();
  }, []);

  const formatWorkDoc = useCallback(() => {
    const ed = workEditorRef.current;
    const action = ed && ed.getAction && ed.getAction('editor.action.formatDocument');
    if (action) {
      Promise.resolve(action.run()).then(() => showToast('已格式化')).catch(() => showToast('格式化失败'));
    } else {
      showToast('该语言暂不支持自动格式化');
    }
  }, [showToast]);

  const copyWorkAll = useCallback(async () => {
    const ed = workEditorRef.current;
    const text = ed ? ed.getValue() : editorValue;
    let ok = false;
    try {
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); ok = true; }
    } catch (e) { ok = false; }
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select();
        ok = document.execCommand('copy'); ta.remove();
      } catch (e) { ok = false; }
    }
    showToast(ok ? '内容已复制' : '复制失败');
  }, [editorValue, showToast]);

  const previewWorkHtml = useCallback(() => {
    const ed = workEditorRef.current;
    const html = ed ? ed.getValue() : editorValue;
    const blob = new Blob([html], { type: 'text/html' });
    window.open(URL.createObjectURL(blob), '_blank');
  }, [editorValue]);

  const isHtmlName = (p) => /\.(html?|xhtml)$/i.test(String(p || ''));

  const editorMenuItems = useCallback(() => [
    { label: '保存', hint: 'Ctrl+S', icon: <SaveRoundedIcon sx={{ fontSize: 15 }} />,
      disabled: !editorPath || !editorEditable, onClick: saveWork },
    { label: '下载当前文件', icon: <DownloadRoundedIcon sx={{ fontSize: 15 }} />,
      disabled: !editorPath, onClick: () => workDownload(editorPath) },
    { divider: true, label: 'd1' },
    { label: '格式化文档', icon: <AutoFixHighRoundedIcon sx={{ fontSize: 15 }} />,
      disabled: !editorPath, onClick: formatWorkDoc },
    { label: '复制全部内容', icon: <ContentCopyRoundedIcon sx={{ fontSize: 15 }} />,
      disabled: !editorPath, onClick: copyWorkAll },
    { label: editorWordWrap === 'on' ? '关闭自动换行' : '开启自动换行', icon: <WrapTextRoundedIcon sx={{ fontSize: 15 }} />,
      onClick: () => setEditorWordWrap((w) => (w === 'on' ? 'off' : 'on')) },
    { divider: true, label: 'd2' },
    { label: '增大字号', hint: String(editorFontSize), onClick: () => setEditorFontSize((s) => Math.min(24, s + 1)) },
    { label: '减小字号', onClick: () => setEditorFontSize((s) => Math.max(10, s - 1)) },
    { label: '重置字号', onClick: () => setEditorFontSize(13) },
    ...(isHtmlName(editorPath) ? [{ label: '在新窗口预览 HTML', icon: <OpenInNewRoundedIcon sx={{ fontSize: 15 }} />, onClick: previewWorkHtml }] : []),
  ], [editorPath, editorEditable, editorWordWrap, editorFontSize, saveWork, workDownload, formatWorkDoc, copyWorkAll, previewWorkHtml]);

  /* ---------------- composer events ---------------- */
  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      void sendMessage();
    }
  };

  const onPaste = (e) => {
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
  };

  const onDrop = (e) => {
    if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
    if (Array.from(e.dataTransfer.types || []).includes('Files')) {
      e.preventDefault();
      addImageFiles(e.dataTransfer.files);
    }
  };
  const onDragOver = (e) => {
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) e.preventDefault();
  };

  const currentModelName = (models.find((m) => m.key === current) || {}).name || '--';

  /* ---------------- render ---------------- */
  const isWork = mode === 'work';
  const hasHistory = msgs.length > 0;

  return (
    <Box sx={{ display: 'flex', height: '100vh', overflow: 'hidden' }}>
      {/* ============ Sidebar ============ */}
      <Drawer
        variant="permanent"
        sx={{
          width: 260, flexShrink: 0,
          '& .MuiDrawer-paper': { width: 260, boxSizing: 'border-box', display: 'flex', flexDirection: 'column' },
        }}
      >
        <Toolbar sx={{ minHeight: 62 }} />
        <Box sx={{ px: 2, pt: 1.25, display: 'flex', alignItems: 'center', gap: 1.25 }}>
          <Avatar sx={{ bgcolor: 'primary.main', width: 38, height: 38, fontSize: 17, fontWeight: 800 }}>O</Avatar>
          <Box sx={{ minWidth: 0 }}>
            <Typography variant="h6" sx={{ lineHeight: 1.15, fontSize: 17 }}>Oxygen</Typography>
            <Typography variant="caption" color="text.secondary" sx={{ fontSize: 11.5 }}>你的本地 AI 助手</Typography>
          </Box>
        </Box>

        <Box sx={{ px: 2, pt: 1.5, pb: 0.5 }}>
          <Button
            fullWidth
            variant="contained"
            startIcon={<AddRoundedIcon />}
            onClick={resetConversation}
            disabled={busy}
            sx={{ py: 0.85, borderRadius: '12px', fontSize: 13.5, boxShadow: '0 4px 12px rgba(11,87,208,.22)', '&:hover': { boxShadow: '0 6px 16px rgba(11,87,208,.28)' } }}
          >
            新建对话
          </Button>
        </Box>

        <Box sx={{ px: 2, pt: 1.75, pb: 0.25 }}>
          <Typography variant="overline" color="text.secondary" sx={{ letterSpacing: 1, fontSize: 10.5, lineHeight: 1.2 }}>模型</Typography>
        </Box>
        <List dense sx={{ px: 1, pb: 0.5, flex: 1, overflowY: 'auto', minHeight: 0 }}>
          {models.length === 0 && (
            <ListItem><Typography variant="caption" color="text.secondary">没有可用模型</Typography></ListItem>
          )}
          {models.map((m) => (
            <ListItemButton
              key={m.key}
              selected={m.key === current}
              onClick={() => selectModel(m.key)}
              sx={{
                borderRadius: '10px', mb: 0.25, py: 0.65, px: 1.1, alignItems: 'center',
                '&.Mui-selected': { bgcolor: '#e3edff' },
                '&.Mui-selected:hover': { bgcolor: '#dbe8ff' },
              }}
            >
              <ListItemIcon sx={{ minWidth: 30 }}>
                {m.key === current
                  ? <CheckRoundedIcon color="primary" sx={{ fontSize: 18 }} />
                  : <SmartToyRoundedIcon sx={{ color: '#9aa7bb', fontSize: 18 }} />}
              </ListItemIcon>
              <ListItemText
                sx={{ my: 0, minWidth: 0 }}
                primary={<Typography variant="subtitle2" noWrap sx={{ fontSize: 12.8, fontWeight: 600 }}>{m.name}</Typography>}
                secondary={
                  <Stack direction="row" spacing={0.6} sx={{ mt: 0.25, alignItems: 'center', minWidth: 0 }}>
                    <Chip label={m.badge || '模型'} size="small" sx={{ height: 17, fontSize: 9.5, borderRadius: '5px', bgcolor: '#e8f0fe', color: '#0b57d0', flexShrink: 0 }} />
                    <Typography component="span" variant="caption" color="text.secondary" noWrap sx={{ fontSize: 11, minWidth: 0 }}>
                      {m.desc || ''}
                    </Typography>
                  </Stack>
                }
                secondaryTypographyProps={{ component: 'div' }}
              />
            </ListItemButton>
          ))}
        </List>

        <Divider sx={{ mx: 2 }} />
        <Box sx={{ px: 2, py: 1.25 }}>
          <Stack direction="row" spacing={1} alignItems="center">
            <Box sx={{ width: 9, height: 9, borderRadius: '50%', bgcolor: statusColor(status.kind), flexShrink: 0 }} />
            <Typography variant="caption" color="text.secondary" noWrap sx={{ fontSize: 11.5 }}>{status.text}</Typography>
          </Stack>
          <Button
            fullWidth
            size="small"
            color="inherit"
            startIcon={<DeleteSweepRoundedIcon />}
            onClick={resetConversation}
            disabled={busy}
            sx={{ mt: 0.75, justifyContent: 'flex-start', color: 'text.secondary', px: 1, fontSize: 12 }}
          >
            清空对话与记忆
          </Button>
        </Box>
      </Drawer>

      {/* ============ Main ============ */}
      <Box sx={{ flexGrow: 1, minWidth: 0, display: 'flex', flexDirection: 'column', bgcolor: 'background.default' }}>
        <AppBar position="static">
          <Toolbar sx={{ gap: 1, minHeight: 62, px: { xs: 2, md: 2.5 } }}>
            <Box sx={{ flexGrow: 1, minWidth: 0 }}>
              <Typography variant="subtitle1" noWrap sx={{ fontWeight: 700, fontSize: 15.5, lineHeight: 1.25 }}>
                {isWork ? '本地文件' : 'Oxygen 智能助手'}
              </Typography>
              <Typography variant="caption" color="text.secondary" noWrap sx={{ fontSize: 11.5, lineHeight: 1.3, display: 'block' }}>
                {isWork ? '查看、编辑和保存本地工作目录中的文本文件' : '办公、联网搜索、编程与知识问答，一句话完成'}
              </Typography>
            </Box>
            <Tooltip title="本地文件 / 对话切换">
              <IconButton
                onClick={() => { if (busyRef.current) { showToast('正在生成中，请稍候'); return; } setMode(isWork ? 'auto' : 'work'); }}
                sx={isWork ? { bgcolor: 'secondary.main', color: 'primary.main' } : { color: 'text.secondary' }}
              >
                {isWork ? <ForumRoundedIcon /> : <FolderOpenRoundedIcon />}
              </IconButton>
            </Tooltip>
            <Chip
              icon={<SmartToyRoundedIcon sx={{ fontSize: 14 }} />}
              label={currentModelName}
              size="small"
              sx={{ bgcolor: '#e8f0fe', color: '#0b57d0', maxWidth: 210, height: 26, borderRadius: '8px', fontSize: 11.5, '& .MuiChip-label': { overflow: 'hidden', textOverflow: 'ellipsis' } }}
            />
            <Chip label={'上下文 ' + (ctx || '--')} size="small" variant="outlined" sx={{ borderColor: '#c9d7f2', color: '#3c5fa8', height: 26, borderRadius: '8px', fontSize: 11.5 }} />
          </Toolbar>
          {busy && <LinearProgress sx={{ height: 2 }} />}
        </AppBar>

        {!isWork ? (
          <>
            {/* ---- chat scroll area ---- */}
            <Box ref={chatScrollRef} sx={{ flex: 1, overflowY: 'auto', px: { xs: 1.5, md: 2.5 }, py: { xs: 1.5, md: 2 } }}>
              <Box sx={{ maxWidth: 880, mx: 'auto' }}>
                {!hasHistory && (
                  <Fade in>
                    <Stack alignItems="center" sx={{ pt: { xs: 4, md: 7 }, textAlign: 'center' }}>
                      <Avatar sx={{ width: 56, height: 56, bgcolor: 'primary.main', fontSize: 26, fontWeight: 800, mb: 2, boxShadow: '0 8px 22px rgba(11,87,208,.28)' }}>O</Avatar>
                      <Typography variant="h5" sx={{ mb: 0.75, fontSize: 22 }}>今天想让我帮你做什么？</Typography>
                      <Typography color="text.secondary" sx={{ mb: 3, maxWidth: 520, fontSize: 13.5 }}>
                        写文档、做表格、生成网页或游戏、联网查资料、看懂图片文字或语音提问，直接说需求就好。
                      </Typography>
                      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, 1fr)' }, gap: 1.25, width: '100%', maxWidth: 780 }}>
                        {SUGGESTIONS.map((s) => (
                          <Card
                            key={s.title}
                            variant="outlined"
                            sx={{ borderColor: '#e3e8f0', borderRadius: '14px', bgcolor: '#fff', '&:hover': { boxShadow: '0 6px 18px rgba(16,36,80,.09)', borderColor: '#c9d7f2', transform: 'translateY(-1px)' }, transition: 'box-shadow .18s, transform .18s, border-color .18s' }}
                          >
                            <CardActionArea
                              onClick={() => { if (busyRef.current) { showToast('正在生成中，请稍候'); return; } void sendMessage(s.prompt); }}
                              sx={{ p: 1.25, height: '100%' }}
                            >
                              <Chip label={s.tag} size="small" sx={{ height: 18, fontSize: 10, borderRadius: '5px', bgcolor: '#e8f0fe', color: '#0b57d0', mb: 0.8 }} />
                              <Typography variant="subtitle2" sx={{ fontSize: 13 }}>{s.title}</Typography>
                              <Typography variant="caption" color="text.secondary" sx={{ fontSize: 11.5, display: 'block', mt: 0.25 }}>{s.sub}</Typography>
                            </CardActionArea>
                          </Card>
                        ))}
                      </Box>
                    </Stack>
                  </Fade>
                )}

                <Stack spacing={2} sx={{ pt: 0.5 }}>
                  {msgs.map((m) => <MessageRow key={m.id || (m.role + Math.random())} m={m} speakingId={speakingId} onSpeak={toggleSpeak} onBubbleClick={onBubbleClick} scrollRef={chatScrollRef} scheduleScroll={scheduleScroll} />)}
                </Stack>
              </Box>
            </Box>

            {/* ---- composer ---- */}
            <Box ref={composerWrapRef} sx={{ px: { xs: 1.5, md: 2.5 }, pb: { xs: 1.25, md: 1.5 }, pt: 0.5 }} onDragOver={onDragOver} onDrop={onDrop}>
              <Box sx={{ maxWidth: 880, mx: 'auto' }}>
                <Collapse in={atts.length > 0}>
                  <Stack direction="row" spacing={0.75} sx={{ mb: 0.75, flexWrap: 'wrap' }}>
                    {atts.map((a) => (
                      <Box key={a.key} sx={{ position: 'relative', width: 80, height: 80, borderRadius: '10px', overflow: 'hidden', border: '1px solid #e3e8f0', bgcolor: '#fff', boxShadow: '0 2px 8px rgba(16,24,40,.07)' }}>
                        <img src={a.preview} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover', opacity: a.status === 'error' ? 0.4 : 1 }} />
                        {a.status === 'analyzing' && (
                          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', bgcolor: 'rgba(255,255,255,.55)' }}>
                            <CircularProgress size={22} />
                          </Box>
                        )}
                        <Tooltip title={a.status === 'ready' ? ('已识别 ' + ((a.meta && a.meta.ocr_lines) || 0) + ' 行文字') : a.status === 'error' ? ('识别失败：' + (a.error || '')) : '正在识别文字...'}>
                          <Box sx={{ position: 'absolute', left: 4, bottom: 4, right: 4 }}>
                            <Chip
                              size="small"
                              label={a.status === 'ready' ? ((a.meta && a.meta.ocr_lines) ? (a.meta.ocr_lines + ' 行') : '就绪') : a.status === 'error' ? '失败' : '识别中'}
                              sx={{ height: 18, fontSize: 10, bgcolor: a.status === 'error' ? 'error.main' : 'rgba(11,87,208,.85)', color: '#fff' }}
                            />
                          </Box>
                        </Tooltip>
                        <IconButton
                          size="small"
                          onClick={() => removeAttachment(a.key)}
                          sx={{ position: 'absolute', top: 2, right: 2, bgcolor: 'rgba(255,255,255,.9)', '&:hover': { bgcolor: '#fff' }, width: 22, height: 22 }}
                        >
                          <CloseRoundedIcon sx={{ fontSize: 14 }} />
                        </IconButton>
                      </Box>
                    ))}
                  </Stack>
                </Collapse>

                <Box sx={{ bgcolor: '#fff', borderRadius: '16px', border: '1px solid #dfe5ef', boxShadow: '0 3px 14px rgba(16,36,80,.07)', px: 1, py: 0.5 }}>
                  <TextField
                    fullWidth
                    multiline
                    minRows={1}
                    maxRows={5}
                    inputRef={inputRef}
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={onKeyDown}
                    onPaste={onPaste}
                    placeholder="描述你想完成的任务，例如：做一个贪吃蛇游戏或季度工作总结..."
                    variant="standard"
                    sx={{ px: 0.75, '& .MuiInput-underline:before, & .MuiInput-underline:after': { display: 'none' }, '& .MuiInputBase-input': { fontSize: 14.5, py: 0.7, lineHeight: 1.55 } }}
                  />
                  <Stack direction="row" alignItems="center" spacing={0.25} sx={{ mt: 0, minHeight: 32 }}>
                    <Tooltip title="上传图片（支持粘贴 / 拖拽）">
                      <span>
                        <IconButton component="span" onClick={() => fileInputRef.current && fileInputRef.current.click()} sx={{ width: 32, height: 32, color: 'text.secondary' }}>
                          <ImageOutlinedIcon sx={{ fontSize: 18 }} />
                        </IconButton>
                      </span>
                    </Tooltip>
                    <Tooltip title={listening ? '点击停止语音输入' : '语音输入'}>
                      <IconButton
                        onClick={toggleMic}
                        sx={listening ? { width: 32, height: 32, color: '#c5221f', bgcolor: '#fde7e9', animation: 'micPulse 1s ease-in-out infinite' } : { width: 32, height: 32, color: 'text.secondary' }}
                      >
                        <MicIcon sx={{ fontSize: 18 }} />
                      </IconButton>
                    </Tooltip>
                    <Typography variant="caption" sx={{ flex: 1, pl: 0.75, fontSize: 11, color: '#7c8aa0', display: { xs: 'none', md: 'block' } }}>
                      Enter 发送 · Shift+Enter 换行 · 可粘贴/拖拽图片识别 · 麦克风语音输入
                    </Typography>
                    <IconButton
                      onClick={() => void sendMessage()}
                      disabled={busy}
                      sx={{
                        bgcolor: 'primary.main', color: '#fff', width: 34, height: 34, borderRadius: '10px',
                        boxShadow: '0 3px 10px rgba(11,87,208,.25)',
                        '&:hover': { bgcolor: '#0946ab' },
                        '&.Mui-disabled': { bgcolor: '#c9d7f2', color: '#fff' },
                      }}
                    >
                      <SendRoundedIcon sx={{ fontSize: 18 }} />
                    </IconButton>
                  </Stack>
                </Box>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/gif,image/bmp"
                  multiple
                  hidden
                  onChange={(e) => { addImageFiles(e.target.files); e.target.value = ''; }}
                />
              </Box>
            </Box>
          </>
        ) : (
          /* ============ Work panel ============ */
          <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', p: { xs: 1.5, md: 2 }, gap: 1.25, overflow: { xs: 'auto', md: 'hidden' } }}>
            <Stack direction={{ xs: 'column', md: 'row' }} spacing={1.25} alignItems={{ md: 'center' }}>
              <TextField
                size="small"
                label="工作目录"
                value={workRoot}
                InputProps={{ readOnly: true }}
                sx={{ flex: 1, '& .MuiOutlinedInput-input': { fontFamily: 'ui-monospace, Consolas, monospace', fontSize: 13 } }}
              />
              <Stack direction="row" spacing={1}>
                <Button variant="outlined" startIcon={<FolderOpenRoundedIcon />} onClick={changeWorkRoot}>更改</Button>
                <Button startIcon={<RefreshRoundedIcon />} onClick={() => loadWork(workPath)}>刷新</Button>
                <Button variant="contained" startIcon={<NoteAddOutlinedIcon />} onClick={newWorkFile}>新建文件</Button>
                <Button variant="outlined" startIcon={<CreateNewFolderOutlinedIcon />} onClick={newWorkDir}>新建目录</Button>
              </Stack>
            </Stack>
            <Typography variant="caption" color="text.secondary">
              {workProject
                ? '默认工作目录是项目内的 workspace/work. 只提供列目录, 读取, 新建和覆盖保存; 不提供删除, 重命名或递归操作.'
                : '当前目录在项目外: 可以读取和列目录; 写入或覆盖需要确认, 覆盖前自动生成 .bak 备份. 不提供删除.'}
            </Typography>
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '300px 1fr' }, gap: 1.25, flex: 1, minHeight: 300, alignItems: 'stretch' }}>
              <Box sx={{ bgcolor: '#fff', border: '1px solid #e3e8f0', borderRadius: '14px', overflowY: 'auto', p: 0.75, minHeight: 0 }}>
                <Typography variant="caption" color="text.secondary" sx={{ px: 1, fontFamily: 'ui-monospace, Consolas, monospace' }}>
                  /{workPath && workPath !== '.' ? workPath : ''}
                </Typography>
                <List dense>
                  {workPath && workPath !== '.' && (
                    <ListItemButton onClick={() => loadWork(workParent || '')} sx={{ borderRadius: 2 }}>
                      <ListItemIcon sx={{ minWidth: 32 }}><ArrowBackRoundedIcon fontSize="small" /></ListItemIcon>
                      <ListItemText primary="返回上级" />
                    </ListItemButton>
                  )}
                  {workEntries.map((e) => (
                    <ListItemButton
                      key={e.path}
                      onClick={() => (e.dir ? loadWork(e.path) : openWork(e.path))}
                      onContextMenu={(ev) => { ev.preventDefault(); setFileMenu({ x: ev.clientX, y: ev.clientY, entry: e }); }}
                      sx={{ borderRadius: 2 }}
                    >
                      <ListItemIcon sx={{ minWidth: 32 }}>
                        {e.dir ? <FolderOutlinedIcon fontSize="small" sx={{ color: '#b06000' }} /> : <DescriptionOutlinedIcon fontSize="small" sx={{ color: '#5b6b82' }} />}
                      </ListItemIcon>
                      <ListItemText
                        primary={<Typography variant="body2" noWrap sx={{ fontSize: 13 }}>{e.name}</Typography>}
                        secondary={e.dir ? '目录' : fmtSize(e.size)}
                        primaryTypographyProps={{ sx: { fontSize: 13 } }}
                        secondaryTypographyProps={{ sx: { fontSize: 11 } }}
                      />
                    </ListItemButton>
                  ))}
                  {!workEntries.length && !(workPath && workPath !== '.') && (
                    <Box sx={{ p: 2, textAlign: 'center' }}>
                      <Typography variant="caption" color="text.secondary">目录为空<br />点击上方“新建文件”开始编辑</Typography>
                    </Box>
                  )}
                </List>
              </Box>
              <Box sx={{ bgcolor: '#fff', border: '1px solid #e3e8f0', borderRadius: '14px', display: 'flex', flexDirection: 'column', minHeight: 0, overflow: 'hidden' }}>
                <Stack direction="row" alignItems="center" sx={{ px: 1.5, py: 0.75, borderBottom: '1px solid #e3e8f0', gap: 1 }}>
                  <Typography variant="subtitle2" noWrap sx={{ flex: 1 }}>
                    {editorPath ? editorPath + ' · ' + fmtSize(editorSize) : '未打开文件'}
                  </Typography>
                  {editorPath && (
                    <>
                      <Button size="small" startIcon={<DownloadRoundedIcon />} href={'/api/work/download?path=' + encodeURIComponent(editorPath)} download>下载</Button>
                      <Button
                        size="small"
                        variant="contained"
                        startIcon={<SaveRoundedIcon />}
                        onClick={saveWork}
                        disabled={!editorEditable}
                      >
                        保存
                      </Button>
                    </>
                  )}
                </Stack>
                <Box sx={{ flex: 1, minHeight: 0, position: 'relative', display: 'flex', flexDirection: 'column' }} onContextMenu={(e) => { e.preventDefault(); setEditorMenu({ x: e.clientX, y: e.clientY }); }}>
                  <React.Suspense fallback={
                    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', bgcolor: '#fff' }}>
                      <CircularProgress size={26} />
                    </Box>
                  }>
                    <MonacoFileEditor
                      path={editorPath}
                      name={editorPath}
                      value={editorValue}
                      editable={!!editorPath && editorEditable}
                      fontSize={editorFontSize}
                      wordWrap={editorWordWrap}
                      onChange={(v) => { setEditorValue(v); setEditorDirty(true); setEditorStatus({ text: '未保存的修改.', kind: '' }); }}
                      onSave={saveWork}
                      onReady={(ed) => { workEditorRef.current = ed; }}
                    />
                  </React.Suspense>
                  {!editorPath && (
                    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', bgcolor: 'rgba(255,255,255,.94)', pointerEvents: 'none', zIndex: 2 }}>
                      <Typography variant="caption" color="text.secondary">选择左侧文件查看内容，或新建文件后在这里编辑。</Typography>
                    </Box>
                  )}
                </Box>
                <Typography variant="caption" sx={{ px: 1.5, py: 0.6, borderTop: '1px solid #e3e8f0', fontSize: 11.5, color: editorStatus.kind === 'err' ? 'error.main' : editorStatus.kind === 'ok' ? 'success.main' : 'text.secondary' }}>
                  {editorStatus.text}
                </Typography>
              </Box>
            </Box>
          </Box>
        )}
      </Box>

      {/* ============ overlays ============ */}
      {editorMenu && (
        <ContextMenu pos={editorMenu} onClose={() => setEditorMenu(null)} items={editorMenuItems()} />
      )}
      {fileMenu && fileMenu.entry && (
        <ContextMenu
          pos={fileMenu}
          onClose={() => setFileMenu(null)}
          items={[
            { label: '打开', icon: <DescriptionOutlinedIcon sx={{ fontSize: 15 }} />,
              onClick: () => (fileMenu.entry.dir ? loadWork(fileMenu.entry.path) : openWork(fileMenu.entry.path)) },
            ...(!fileMenu.entry.dir ? [{ label: '下载', icon: <DownloadRoundedIcon sx={{ fontSize: 15 }} />,
              onClick: () => workDownload(fileMenu.entry.path) }] : []),
            { label: '刷新目录', icon: <RefreshRoundedIcon sx={{ fontSize: 15 }} />, onClick: () => loadWork(workPath) },
          ]}
        />
      )}
      <Snackbar
        open={!!toastState}
        autoHideDuration={toastState && toastState.text && toastState.text.indexOf('失败') >= 0 ? 4200 : 2800}
        onClose={() => setToastState(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      >
        <Alert
          variant="filled"
          severity={toastState && toastState.text && (toastState.text.indexOf('失败') >= 0 || toastState.text.indexOf('错误') >= 0) ? 'error' : 'info'}
          sx={{ borderRadius: '10px' }}
        >
          {toastState ? toastState.text : ''}
        </Alert>
      </Snackbar>

      <Dialog open={!!lightbox} onClose={() => setLightbox(null)} maxWidth="lg" PaperProps={{ sx: { bgcolor: 'transparent', boxShadow: 'none', overflow: 'visible' } }}>
        <Box sx={{ position: 'relative' }}>
          <IconButton onClick={() => setLightbox(null)} sx={{ position: 'absolute', top: -14, right: -14, bgcolor: '#fff', boxShadow: 3, zIndex: 1 }}>
            <CloseRoundedIcon />
          </IconButton>
          <DialogContent sx={{ p: 0, textAlign: 'center' }}>
            {lightbox && <img src={lightbox.url} alt={lightbox.name} style={{ maxWidth: '90vw', maxHeight: '80vh', borderRadius: 12, background: '#fff' }} />}
            {lightbox && <Typography variant="caption" sx={{ color: '#eef3fb', display: 'block', mt: 1 }}>{lightbox.name}</Typography>}
          </DialogContent>
        </Box>
      </Dialog>
    </Box>
  );
}

/* ---------------- context menu ---------------- */
function ContextMenu({ pos, onClose, items }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    const close = () => onClose();
    window.addEventListener('click', close);
    window.addEventListener('contextmenu', close);
    window.addEventListener('resize', close);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('click', close);
      window.removeEventListener('contextmenu', close);
      window.removeEventListener('resize', close);
      window.removeEventListener('keydown', onKey);
    };
  }, [onClose]);
  if (!pos) return null;
  const x = Math.min(pos.x, window.innerWidth - 230);
  const y = Math.min(pos.y, window.innerHeight - items.length * 34 - 20);
  return (
    <Box
      className="ctx-menu"
      sx={{
        position: 'fixed', left: Math.max(6, x), top: Math.max(6, y), zIndex: 1400,
        bgcolor: '#fff', border: '1px solid #e3e8f0', borderRadius: '10px', py: 0.5,
        boxShadow: '0 10px 34px rgba(16,36,80,.16)', minWidth: 200,
      }}
      onClick={(e) => e.stopPropagation()}
      onContextMenu={(e) => e.preventDefault()}
    >
      {items.map((it, i) => it.divider ? (
        <Divider key={'dv' + i} sx={{ my: 0.5 }} />
      ) : (
        <Box
          key={it.label}
          onClick={() => { if (!it.disabled) { it.onClick && it.onClick(); } onClose(); }}
          sx={{
            px: 1.5, py: 0.75, display: 'flex', alignItems: 'center', gap: 1,
            fontSize: 12.5, cursor: it.disabled ? 'default' : 'pointer',
            color: it.disabled ? '#b6c0cf' : '#1f2733',
            '&:hover': it.disabled ? {} : { bgcolor: '#f2f6ff' },
          }}
        >
          {it.icon}
          <span>{it.label}</span>
          {it.hint && <span style={{ marginLeft: 'auto', color: '#9aa7bb', fontSize: 11 }}>{it.hint}</span>}
        </Box>
      ))}
    </Box>
  );
}

/* ---------------- message row ---------------- */
function MessageRow({ m, speakingId, onSpeak, onBubbleClick, scheduleScroll }) {
  const isUser = m.role === 'user';
  const streaming = !!m.streaming;
  const meta = !streaming && m.meta ? m.meta : '';
  const speakId = m.id;
  const isSpeaking = speakingId === speakId;
  const hasAtt = isUser && !!(m.attachments && m.attachments.length);

  useEffect(() => {
    // After final render of a finished message, keep view pinned to bottom.
    if (!streaming) scheduleScroll && scheduleScroll();
  }, [m.text, m.files, m.sources, streaming, scheduleScroll]);

  return (
    <Stack
      direction="row"
      className={'msg-row ' + (isUser ? 'user' : 'assistant')}
      sx={{ alignItems: 'flex-start', flexDirection: isUser ? 'row-reverse' : 'row', gap: '10px' }}
    >
      <Avatar2 role={m.role} />
      <Box sx={{ maxWidth: { xs: '90%', md: '74%' }, minWidth: 0 }}>
        <Box
          sx={{
            px: hasAtt ? '8px' : 1.6, py: hasAtt ? '8px' : 1.0,
            borderRadius: isUser ? '16px 16px 4px 16px' : '16px 16px 16px 4px',
            bgcolor: isUser ? 'primary.main' : m.isError ? '#fdecea' : '#ffffff',
            color: isUser ? '#fff' : 'text.primary',
            border: isUser ? 'none' : '1px solid #e3e8f0',
            boxShadow: isUser ? '0 2px 8px rgba(11,87,208,.16)' : '0 1px 4px rgba(16,36,80,.05)',
          }}
        >
          {isUser ? (
            <>
              {m.attachments && m.attachments.length > 0 && (
                <Box
                  className="md-attachments"
                  onClick={onBubbleClick}
                  dangerouslySetInnerHTML={{ __html: attachmentsHTML(m.attachments) }}
                  sx={{ mb: m.content ? '6px' : 0 }}
                />
              )}
              <Typography variant="body1" sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 14.5, lineHeight: 1.6, px: hasAtt ? '4px' : 0, pb: hasAtt ? '2px' : 0 }}>
                {m.content}
              </Typography>
            </>
          ) : streaming && !m.text ? (
            <Stack direction="row" spacing={1.2} alignItems="center" sx={{ py: 0.4 }}>
              <Box className="typing-dots"><i /><i /><i /></Box>
              <Typography variant="body2" color="text.secondary">{m.phase || '正在思考...'}</Typography>
            </Stack>
          ) : (
            <MarkdownHtml text={m.text} live={streaming} onBubbleClick={onBubbleClick} />
          )}
          {!streaming && m.files && m.files.length > 0 && (
            <Box onClick={onBubbleClick} dangerouslySetInnerHTML={{ __html: fileCardsHTML(m.files) }} sx={{ mt: 1 }} />
          )}
          {!streaming && m.sources && m.sources.length > 0 && (
            <Box onClick={onBubbleClick} dangerouslySetInnerHTML={{ __html: sourcesHTML(m.sources) }} sx={{ mt: 1 }} />
          )}
          {!streaming && m.rawSnippet && (
            <details className="md-raw">
              <summary>查看模型原始输出（未通过 JSON 校验）</summary>
              <pre>{m.rawSnippet}</pre>
            </details>
          )}
          {!streaming && m.text && !isUser && (
            <Box sx={{ mt: 1, display: 'flex', gap: 1 }}>
              <Button
                size="small"
                variant="outlined"
                startIcon={isSpeaking ? <StopRoundedIcon /> : <VolumeUpRoundedIcon />}
                onClick={() => onSpeak(speakId, m.text)}
                sx={{ borderRadius: '8px', fontSize: 11.5, py: 0.15, px: 1, borderColor: isSpeaking ? '#0b57d0' : '#dce2ee', color: isSpeaking ? '#0b57d0' : '#3c4a63', bgcolor: isSpeaking ? '#e8f0fe' : 'inherit' }}
              >
                {isSpeaking ? '停止' : '朗读'}
              </Button>
            </Box>
          )}
        </Box>
        {meta && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.4, px: 0.75, fontSize: 11 }}>
            {meta}
          </Typography>
        )}
        {streaming && m.text && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5, px: 1 }}>
            生成中 · Enter 可停止输入
          </Typography>
        )}
      </Box>
    </Stack>
  );
}
