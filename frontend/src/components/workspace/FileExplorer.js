import React, { useState } from "react";
import { Button, Popconfirm, Tooltip } from "antd";
import {
  DeleteOutlined,
  EditOutlined,
  FileAddOutlined,
  FileOutlined,
  FolderOutlined,
  LockOutlined,
} from "@ant-design/icons";
import PathModal from "./PathModal";
import { baseName, sortForExplorer } from "./workspaceUtils";

/**
 * File list for the workspace, grouped by folder.
 * Required files are pinned: they cannot be renamed or deleted.
 *
 * Props: files, activePath, requiredFiles, dirtyPaths (Set), readOnly,
 *        onOpen(path), onCreate(path), onRename(oldPath, newPath), onDelete(path)
 */
export default function FileExplorer({
  files,
  activePath,
  requiredFiles = [],
  dirtyPaths = new Set(),
  readOnly = false,
  onOpen,
  onCreate,
  onRename,
  onDelete,
}) {
  const [modal, setModal] = useState(null); // { mode: "create" | "rename", path? }
  const required = new Set(requiredFiles);
  const isPinned = (path) => required.has(path) || required.has(baseName(path));

  const rows = [];
  let lastDir = null;
  for (const file of sortForExplorer(files)) {
    const parts = file.path.split("/");
    const dir = parts.slice(0, -1).join("/");
    if (dir && dir !== lastDir) {
      rows.push({ type: "dir", key: `dir:${dir}`, label: dir });
    }
    lastDir = dir;
    rows.push({ type: "file", key: file.path, file, depth: dir ? 1 : 0 });
  }

  return (
    <div style={styles.container} aria-label="Files">
      <div style={styles.header}>
        <span>FILES</span>
        {!readOnly && (
          <Tooltip title="New file">
            <Button
              size="small"
              type="text"
              aria-label="New file"
              icon={<FileAddOutlined style={{ color: "#abb2bf" }} />}
              onClick={() => setModal({ mode: "create" })}
            />
          </Tooltip>
        )}
      </div>
      <div style={styles.list}>
        {rows.map((row) =>
          row.type === "dir" ? (
            <div key={row.key} style={styles.dirRow}>
              <FolderOutlined style={{ marginRight: 6 }} />
              {row.label}
            </div>
          ) : (
            <div
              key={row.key}
              role="button"
              tabIndex={0}
              aria-current={row.file.path === activePath ? "true" : undefined}
              data-testid={`file-${row.file.path}`}
              style={{
                ...styles.fileRow,
                paddingLeft: 10 + row.depth * 14,
                backgroundColor: row.file.path === activePath ? "#37373d" : "transparent",
              }}
              onClick={() => onOpen(row.file.path)}
              onKeyDown={(e) => {
                if (e.key === "Enter") onOpen(row.file.path);
              }}
            >
              <FileOutlined style={{ marginRight: 6, color: "#61afef" }} />
              <span style={styles.fileName} title={row.file.path}>
                {baseName(row.file.path)}
              </span>
              {dirtyPaths.has(row.file.path) && <span style={styles.dirty} aria-label="unsaved">●</span>}
              {isPinned(row.file.path) ? (
                <Tooltip title="Required by your instructor">
                  <LockOutlined style={styles.icon} aria-label="required file" />
                </Tooltip>
              ) : (
                !readOnly && (
                  <span style={styles.actions} onClick={(e) => e.stopPropagation()}>
                    <Tooltip title="Rename">
                      <EditOutlined
                        aria-label={`Rename ${row.file.path}`}
                        style={styles.icon}
                        onClick={() => setModal({ mode: "rename", path: row.file.path })}
                      />
                    </Tooltip>
                    <Popconfirm
                      title={`Delete ${row.file.path}?`}
                      okText="Delete"
                      okButtonProps={{ danger: true }}
                      onConfirm={() => onDelete(row.file.path)}
                    >
                      <DeleteOutlined aria-label={`Delete ${row.file.path}`} style={styles.icon} />
                    </Popconfirm>
                  </span>
                )
              )}
            </div>
          )
        )}
      </div>
      <PathModal
        open={!!modal}
        title={modal?.mode === "rename" ? `Rename ${modal.path}` : "New file"}
        initialPath={modal?.mode === "rename" ? modal.path : ""}
        files={files}
        ignorePath={modal?.mode === "rename" ? modal.path : null}
        onCancel={() => setModal(null)}
        onOk={(path) => {
          if (modal.mode === "rename") onRename(modal.path, path);
          else onCreate(path);
          setModal(null);
        }}
      />
    </div>
  );
}

const styles = {
  container: {
    display: "flex",
    flexDirection: "column",
    width: 200,
    minWidth: 160,
    backgroundColor: "#21252b",
    borderRight: "1px solid #181a1f",
    color: "#abb2bf",
    fontSize: 13,
  },
  header: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    padding: "4px 6px 4px 10px",
    fontSize: 11,
    letterSpacing: 1,
    color: "#7f848e",
  },
  list: { overflowY: "auto", flex: 1 },
  dirRow: { padding: "3px 10px", color: "#7f848e", whiteSpace: "nowrap" },
  fileRow: {
    display: "flex",
    alignItems: "center",
    padding: "3px 8px",
    cursor: "pointer",
    whiteSpace: "nowrap",
  },
  fileName: { overflow: "hidden", textOverflow: "ellipsis", flex: 1 },
  dirty: { color: "#e5c07b", marginLeft: 4, fontSize: 10 },
  actions: { display: "flex", gap: 6, marginLeft: 6 },
  icon: { color: "#7f848e", fontSize: 12, marginLeft: 6 },
};
