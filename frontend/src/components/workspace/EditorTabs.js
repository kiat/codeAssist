import React from "react";
import { CloseOutlined } from "@ant-design/icons";
import { baseName } from "./workspaceUtils";

/**
 * Open-file tabs above the editor.
 *
 * Props: openPaths, activePath, dirtyPaths (Set), onSelect(path), onClose(path)
 */
export default function EditorTabs({ openPaths, activePath, dirtyPaths = new Set(), onSelect, onClose }) {
  return (
    <div role="tablist" style={styles.bar}>
      {openPaths.map((path) => {
        const active = path === activePath;
        return (
          <div
            key={path}
            role="tab"
            aria-selected={active}
            title={path}
            style={{
              ...styles.tab,
              backgroundColor: active ? "#1e1e1e" : "#2d2d2d",
              color: active ? "#ffffff" : "#9da5b4",
              borderTop: active ? "1px solid #528bff" : "1px solid transparent",
            }}
            onClick={() => onSelect(path)}
          >
            <span>{baseName(path)}</span>
            {dirtyPaths.has(path) && <span style={styles.dirty}>●</span>}
            {openPaths.length > 1 && (
              <CloseOutlined
                aria-label={`Close ${path}`}
                style={styles.close}
                onClick={(e) => {
                  e.stopPropagation();
                  onClose(path);
                }}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}

const styles = {
  bar: {
    display: "flex",
    overflowX: "auto",
    backgroundColor: "#252526",
    borderBottom: "1px solid #181a1f",
    flexShrink: 0,
  },
  tab: {
    display: "flex",
    alignItems: "center",
    gap: 6,
    padding: "5px 10px",
    fontSize: 12,
    cursor: "pointer",
    whiteSpace: "nowrap",
    borderRight: "1px solid #181a1f",
  },
  dirty: { color: "#e5c07b", fontSize: 10 },
  close: { fontSize: 10, marginLeft: 2 },
};
