/* Monaco Editor bootstrap: local bundle + workers (no CDN, offline). */
import * as monaco from 'monaco-editor';
import editorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker';
import jsonWorker from 'monaco-editor/esm/vs/language/json/json.worker?worker';
import cssWorker from 'monaco-editor/esm/vs/language/css/css.worker?worker';
import htmlWorker from 'monaco-editor/esm/vs/language/html/html.worker?worker';
import tsWorker from 'monaco-editor/esm/vs/language/typescript/ts.worker?worker';

self.MonacoEnvironment = {
  getWorker(_label, label) {
    if (label === 'json') return new jsonWorker();
    if (label === 'css' || label === 'scss' || label === 'less') return new cssWorker();
    if (label === 'html' || label === 'handlebars' || label === 'razor') return new htmlWorker();
    if (label === 'typescript' || label === 'javascript') return new tsWorker();
    return new editorWorker();
  },
};

monaco.editor.defineTheme('oxygen-light', {
  base: 'vs',
  inherit: true,
  rules: [],
  colors: { 'editor.background': '#ffffff', 'editorLineNumber.foreground': '#9aa7bb' },
});

export const EXT_LANGUAGE = {
  html: 'html', htm: 'html', xhtml: 'html',
  css: 'css', scss: 'scss', less: 'less',
  js: 'javascript', mjs: 'javascript', jsx: 'javascript',
  ts: 'typescript', tsx: 'typescript',
  json: 'json', jsonc: 'json',
  md: 'markdown', markdown: 'markdown',
  py: 'python', pyw: 'python',
  sh: 'shell', bash: 'shell', zsh: 'shell',
  bat: 'bat', cmd: 'bat',
  ps1: 'powershell',
  yaml: 'yaml', yml: 'yaml',
  xml: 'xml', svg: 'xml',
  sql: 'sql',
  toml: 'ini', ini: 'ini', cfg: 'ini', conf: 'ini',
  go: 'go', java: 'java', c: 'cpp', h: 'cpp', cpp: 'cpp', hpp: 'cpp', cc: 'cpp',
  rs: 'rust', php: 'php', rb: 'ruby', kt: 'kotlin', swift: 'swift',
  cs: 'csharp', dart: 'dart', lua: 'lua', perl: 'perl', r: 'r',
  dockerfile: 'dockerfile', graphql: 'graphql', gql: 'graphql',
};

export function languageForName(name) {
  const ext = String(name || '').split('.').pop().toLowerCase();
  return EXT_LANGUAGE[ext] || 'plaintext';
}

export default monaco;
