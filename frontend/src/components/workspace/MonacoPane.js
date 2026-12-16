import React, { useRef } from "react";
import Editor from "@monaco-editor/react";
import "./monacoSetup";
import { languageForPath } from "./workspaceUtils";

const OPTIONS = {
  fontSize: 13,
  fontFamily: "'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace",
  minimap: { enabled: true },
  scrollBeyondLastLine: false,
  automaticLayout: true,
  tabSize: 4,
  insertSpaces: true,
  wordWrap: "off",
  renderWhitespace: "selection",
};

/**
 * One Monaco editor that shows the active file. Each file gets its own
 * Monaco model (keyed by `path`), so undo history and cursor position are
 * kept per file when switching tabs, like VS Code.
 *
 * Props: path, value, onChange(value), readOnly, onCursorChange({line, column})
 */
export default function MonacoPane({ path, value, onChange, readOnly = false, onCursorChange }) {
  // Monaco keeps the handlers registered at mount, so they read the latest props through refs.
  const onCursorChangeRef = useRef(onCursorChange);
  onCursorChangeRef.current = onCursorChange;

  const handleMount = (editor) => {
    editor.onDidChangeCursorPosition((e) => {
      onCursorChangeRef.current?.({ line: e.position.lineNumber, column: e.position.column });
    });
    // Ctrl/Cmd+S is not bound here: Monaco has no default binding for it, so
    // the key reaches the page's window listener, which saves the draft.
  };

  return (
    <Editor
      height="100%"
      theme="vs-dark"
      path={path}
      language={languageForPath(path)}
      value={value}
      onChange={(next) => onChange(next ?? "")}
      onMount={handleMount}
      options={{ ...OPTIONS, readOnly }}
    />
  );
}
