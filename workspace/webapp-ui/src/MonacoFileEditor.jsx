import React, { useEffect, useRef } from 'react';
import monaco, { languageForName } from './monacoSetup.js';

/* Thin React wrapper around a single Monaco editor instance.
 * The editor is created once; file switches swap model content + language. */
export default function MonacoFileEditor({ path, name, value, editable, fontSize, wordWrap, onChange, onSave, onContextMenu }) {
  const hostRef = useRef(null);
  const editorRef = useRef(null);
  const saveRef = useRef(onSave);
  const readOnlyRef = useRef(!editable);
  saveRef.current = onSave;
  readOnlyRef.current = !editable;

  useEffect(() => {
    const editor = monaco.editor.create(hostRef.current, {
      value: '',
      language: 'plaintext',
      theme: 'oxygen-light',
      fontSize: 13,
      lineHeight: 20,
      fontFamily: 'ui-monospace, Consolas, "Cascadia Mono", "Courier New", monospace',
      minimap: { enabled: false },
      automaticLayout: true,
      scrollBeyondLastLine: false,
      wordWrap: wordWrap === undefined ? 'off' : wordWrap,
      readOnly: readOnlyRef.current,
      contextmenu: false,
      renderLineHighlight: 'line',
      smoothScrolling: true,
      padding: { top: 10, bottom: 10 },
      tabSize: 2,
    });
    editorRef.current = editor;
    window.monacoDebug = { editor };
    requestAnimationFrame(() => editor.layout());
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => saveRef.current && saveRef.current());
    editor.onDidChangeModelContent(() => {
      if (onChange) onChange(editor.getValue());
    });
    return () => { editor.dispose(); editorRef.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // External value updates (opening / switching files).
  const lastPathRef = useRef('');
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    const model = editor.getModel();
    if (model.getValue() !== value) {
      const position = editor.getPosition();
      model.setValue(value || '');
      if (position && lastPathRef.current === path) editor.setPosition(position);
    }
    monaco.editor.setModelLanguage(model, languageForName(name));
    editor.updateOptions({ readOnly: readOnlyRef.current });
    lastPathRef.current = path;
  }, [value, name, path]);

  useEffect(() => {
    editorRef.current && editorRef.current.updateOptions({ wordWrap: wordWrap || 'off' });
  }, [wordWrap]);

  useEffect(() => {
    editorRef.current && editorRef.current.updateOptions({ fontSize: fontSize || 13 });
  }, [fontSize]);

  return (
    <div
      ref={hostRef}
      className="monaco-host"
      style={{ position: 'absolute', inset: 0 }}
      onContextMenu={(e) => {
        if (onContextMenu) { e.preventDefault(); onContextMenu(e); }
      }}
    />
  );
}
