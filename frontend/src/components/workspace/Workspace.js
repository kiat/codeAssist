import React, { useEffect, useMemo, useState } from "react";
import { Alert, Button, Space, Tag, Tooltip } from "antd";
import {
  CaretRightOutlined,
  CheckCircleFilled,
  ClockCircleOutlined,
  CloudUploadOutlined,
  CodeOutlined,
  HistoryOutlined,
  PlayCircleOutlined,
  SaveOutlined,
} from "@ant-design/icons";
import EditorTabs from "./EditorTabs";
import FileExplorer from "./FileExplorer";
import MonacoPane from "./MonacoPane";
import NotebookView from "../NotebookView";
import { baseName, languageForPath } from "./workspaceUtils";

/**
 * VS Code-style workspace: file explorer, tabs, and a Monaco editor.
 * The page owns the files; this component owns which tabs are open.
 *
 * Props:
 *   files            – [{ path, content }]
 *   onFilesChange    – (nextFiles) => void
 *   activePath       – path shown in the editor (also what Run runs)
 *   onActivePathChange – (path) => void
 *   savedFiles       – files as last saved, for unsaved-change markers
 *   requiredFiles    – instructor-required names; pinned in the explorer
 *   readOnly, autoSaveStatus ('idle' | 'saving' | 'saved' | 'error')
 *   onSave, onRun, onSubmit, onRequestFeedback, onOpenHistory
 */
export default function Workspace({
  files,
  onFilesChange,
  activePath,
  onActivePathChange,
  savedFiles = [],
  requiredFiles = [],
  readOnly = false,
  autoSaveStatus = "idle",
  onSave,
  onRun,
  onSubmit,
  onRequestFeedback,
  onOpenHistory,
}) {
  const [openPaths, setOpenPaths] = useState(() => (activePath ? [activePath] : []));
  const [cursor, setCursor] = useState({ line: 1, column: 1 });

  // Keep the tab list in step with the files (e.g. after a version restore).
  useEffect(() => {
    const paths = new Set(files.map((f) => f.path));
    setOpenPaths((open) => {
      const kept = open.filter((p) => paths.has(p));
      if (activePath && paths.has(activePath) && !kept.includes(activePath)) kept.push(activePath);
      return kept.length === open.length && kept.every((p, i) => p === open[i]) ? open : kept;
    });
  }, [files, activePath]);

  const dirtyPaths = useMemo(() => {
    const saved = new Map(savedFiles.map((f) => [f.path, f.content]));
    return new Set(files.filter((f) => saved.get(f.path) !== f.content).map((f) => f.path));
  }, [files, savedFiles]);

  const activeFile = files.find((f) => f.path === activePath) || files[0];

  const open = (path) => {
    setOpenPaths((paths) => (paths.includes(path) ? paths : [...paths, path]));
    onActivePathChange(path);
  };

  const closeTab = (path) => {
    const remaining = openPaths.filter((p) => p !== path);
    setOpenPaths(remaining);
    if (path === activePath && remaining.length) onActivePathChange(remaining[remaining.length - 1]);
  };

  const updateContent = (content) => {
    if (!activeFile) return;
    onFilesChange(files.map((f) => (f.path === activeFile.path ? { ...f, content } : f)));
  };

  const createFile = (path) => {
    onFilesChange([...files, { path, content: "" }]);
    open(path);
  };

  const renameFile = (oldPath, newPath) => {
    onFilesChange(files.map((f) => (f.path === oldPath ? { ...f, path: newPath } : f)));
    setOpenPaths((paths) => paths.map((p) => (p === oldPath ? newPath : p)));
    if (activePath === oldPath) onActivePathChange(newPath);
  };

  const deleteFile = (path) => {
    const remaining = files.filter((f) => f.path !== path);
    onFilesChange(remaining);
    const tabs = openPaths.filter((p) => p !== path);
    setOpenPaths(tabs);
    if (activePath === path) onActivePathChange(tabs[tabs.length - 1] || remaining[0]?.path);
  };

  const content = activeFile?.content ?? "";
  const lines = content.split("\n");

  return (
    <div style={styles.container}>
      <div style={styles.toolbar}>
        <Space size="small" wrap>
          <CodeOutlined style={{ color: "#1890ff" }} />
          <span style={styles.title}>
            {files.length} {files.length === 1 ? "file" : "files"}
          </span>
          {activeFile && (
            <Tag color="blue" style={{ marginLeft: 4 }}>
              {languageForPath(activeFile.path).toUpperCase()}
            </Tag>
          )}
        </Space>
        <Space size="small" wrap>
          <SaveStatus status={autoSaveStatus} dirty={dirtyPaths.size > 0} />
          <Tooltip title="Save draft (Ctrl+S)">
            <Button size="small" icon={<SaveOutlined />} onClick={onSave} disabled={readOnly}>
              Save
            </Button>
          </Tooltip>
          <Tooltip title="View version history">
            <Button size="small" icon={<HistoryOutlined />} onClick={onOpenHistory}>
              History
            </Button>
          </Tooltip>
          <Tooltip title={activeFile ? `Run ${baseName(activeFile.path)}` : "Run your code"}>
            <Button size="small" icon={<CaretRightOutlined />} onClick={onRun} disabled={readOnly}>
              Run
            </Button>
          </Tooltip>
          <Tooltip title="Ask AI for feedback on your code">
            <Button size="small" type="primary" ghost icon={<PlayCircleOutlined />} onClick={onRequestFeedback}>
              Get Feedback
            </Button>
          </Tooltip>
          <Button size="small" type="primary" icon={<CloudUploadOutlined />} onClick={onSubmit} disabled={readOnly}>
            Submit for Grading
          </Button>
        </Space>
      </div>

      <div style={styles.body}>
        <FileExplorer
          files={files}
          activePath={activeFile?.path}
          requiredFiles={requiredFiles}
          dirtyPaths={dirtyPaths}
          readOnly={readOnly}
          onOpen={open}
          onCreate={createFile}
          onRename={renameFile}
          onDelete={deleteFile}
        />
        <div style={styles.editorColumn}>
          <EditorTabs
            openPaths={openPaths}
            activePath={activeFile?.path}
            dirtyPaths={dirtyPaths}
            onSelect={open}
            onClose={closeTab}
          />
          <div style={styles.editor}>
            {activeFile && /\.ipynb$/i.test(activeFile.path) ? (
              <div style={styles.notebook}>
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 8 }}
                  message="Notebooks are read-only here"
                  description="Edit the notebook in Jupyter (or VS Code, JupyterLab, Colab), then submit it with file upload."
                />
                <NotebookView source={activeFile.content} />
              </div>
            ) : (
              activeFile && (
              <MonacoPane
                path={activeFile.path}
                value={content}
                onChange={updateContent}
                readOnly={readOnly}
                onCursorChange={setCursor}
              />
              )
            )}
          </div>
        </div>
      </div>

      <div style={styles.statusBar}>
        <span>{activeFile?.path}</span>
        <span>
          Ln {cursor.line}, Col {cursor.column} | {lines.length} lines | {content.length} chars
        </span>
      </div>
    </div>
  );
}

function SaveStatus({ status, dirty }) {
  if (status === "saving") {
    return (
      <Tag icon={<ClockCircleOutlined />} color="processing">
        Saving...
      </Tag>
    );
  }
  if (status === "error") return <Tag color="error">Save failed</Tag>;
  if (status === "saved" || !dirty) {
    return (
      <Tag icon={<CheckCircleFilled />} color="success">
        Saved
      </Tag>
    );
  }
  return (
    <Tag icon={<ClockCircleOutlined />} color="default">
      Unsaved changes
    </Tag>
  );
}

const styles = {
  container: {
    display: "flex",
    flexDirection: "column",
    border: "1px solid #3e4451",
    borderRadius: 6,
    overflow: "hidden",
    backgroundColor: "#1e1e1e",
    height: "100%",
    minHeight: 0,
  },
  toolbar: {
    display: "flex",
    justifyContent: "space-between",
    alignItems: "center",
    flexWrap: "wrap",
    gap: 8,
    padding: "6px 12px",
    borderBottom: "1px solid #3e4451",
    backgroundColor: "#21252b",
    flexShrink: 0,
  },
  title: { fontWeight: 600, fontSize: 13, color: "#abb2bf" },
  body: { display: "flex", flex: 1, minHeight: 0 },
  editorColumn: { display: "flex", flexDirection: "column", flex: 1, minWidth: 0 },
  editor: { flex: 1, minHeight: 0 },
  notebook: { height: "100%", overflow: "auto", padding: 12, backgroundColor: "#ffffff" },
  statusBar: {
    display: "flex",
    justifyContent: "space-between",
    alignItems: "center",
    padding: "2px 12px",
    borderTop: "1px solid #3e4451",
    backgroundColor: "#007acc",
    fontSize: 11,
    color: "#ffffff",
    flexShrink: 0,
  },
};
