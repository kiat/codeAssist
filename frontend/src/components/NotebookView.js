import React, { useMemo } from "react";
import { Alert } from "antd";

const ANSI = /\x1b\[[0-9;]*m/g; // eslint-disable-line no-control-regex
const MAX_OUTPUT_CHARS = 20000;

const asText = (value) => (Array.isArray(value) ? value.join("") : typeof value === "string" ? value : "");
const clip = (text) => (text.length > MAX_OUTPUT_CHARS ? `${text.slice(0, MAX_OUTPUT_CHARS)}\n… (output cut)` : text);

/** Parse notebook JSON. Returns { cells, language } or null for something that is not a notebook. */
export function parseNotebook(source) {
  let notebook = source;
  if (typeof source === "string") {
    try {
      notebook = JSON.parse(source);
    } catch {
      return null;
    }
  }
  if (!notebook || typeof notebook !== "object" || !Array.isArray(notebook.cells)) return null;
  const language = notebook.metadata?.language_info?.name || notebook.metadata?.kernelspec?.language || "python";
  return { cells: notebook.cells.filter((c) => c && typeof c === "object"), language };
}

function Output({ output }) {
  if (output.output_type === "stream") {
    return (
      <pre style={{ ...styles.output, color: output.name === "stderr" ? "#a8071a" : undefined }}>
        {clip(asText(output.text))}
      </pre>
    );
  }
  if (output.output_type === "error") {
    const traceback = asText(Array.isArray(output.traceback) ? output.traceback.join("\n") : "").replace(ANSI, "");
    return (
      <pre style={{ ...styles.output, color: "#a8071a" }}>
        {clip(traceback || `${output.ename}: ${output.evalue}`)}
      </pre>
    );
  }
  if (output.output_type === "execute_result" || output.output_type === "display_data") {
    const data = output.data || {};
    // Only plain text is shown; HTML and images are not rendered from student files.
    if (data["text/plain"] !== undefined) return <pre style={styles.output}>{clip(asText(data["text/plain"]))}</pre>;
    const kinds = Object.keys(data);
    if (kinds.length) return <div style={styles.placeholder}>[{kinds.join(", ")} output not shown]</div>;
  }
  return null;
}

/**
 * Read-only view of a Jupyter notebook: markdown and code cells with their
 * text outputs. Markdown is shown as text (not rendered as HTML), so a
 * student's notebook cannot inject markup into the page.
 *
 * Props: source (notebook JSON string or object), showOutputs (default true)
 */
export default function NotebookView({ source, showOutputs = true }) {
  const notebook = useMemo(() => parseNotebook(source), [source]);

  if (!notebook) {
    return <Alert type="warning" showIcon message="This file is not a valid Jupyter notebook." />;
  }
  if (!notebook.cells.length) {
    return <Alert type="info" showIcon message="This notebook has no cells." />;
  }

  return (
    <div data-testid="notebook-view" style={styles.notebook}>
      {notebook.cells.map((cell, index) => {
        const source = asText(cell.source);
        if (cell.cell_type === "markdown") {
          return (
            <div key={cell.id || index} style={styles.markdown} data-testid="markdown-cell">
              {source}
            </div>
          );
        }
        if (cell.cell_type !== "code") return null;
        const outputs = Array.isArray(cell.outputs) ? cell.outputs : [];
        return (
          <div key={cell.id || index} style={styles.cell} data-testid="code-cell">
            <div style={styles.prompt}>In [{cell.execution_count ?? " "}]:</div>
            <div style={styles.body}>
              <pre style={styles.code} aria-label={`${notebook.language} code`}>
                {source}
              </pre>
              {showOutputs && outputs.map((output, i) => <Output key={i} output={output} />)}
            </div>
          </div>
        );
      })}
    </div>
  );
}

const mono = "'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace";

const styles = {
  notebook: { display: "flex", flexDirection: "column", gap: 8, maxHeight: 600, overflowY: "auto", padding: 4 },
  markdown: { whiteSpace: "pre-wrap", padding: "4px 8px 4px 72px", lineHeight: 1.5 },
  cell: { display: "flex", gap: 8 },
  prompt: { width: 64, flexShrink: 0, textAlign: "right", fontFamily: mono, fontSize: 12, color: "#2f54eb", paddingTop: 6 },
  body: { flex: 1, minWidth: 0 },
  code: {
    margin: 0,
    padding: "6px 10px",
    background: "#f6f8fa",
    border: "1px solid #e1e4e8",
    borderRadius: 4,
    fontFamily: mono,
    fontSize: 12,
    whiteSpace: "pre",
    overflowX: "auto",
  },
  output: { margin: "4px 0 0", padding: "4px 10px", fontFamily: mono, fontSize: 12, whiteSpace: "pre-wrap", overflowX: "auto" },
  placeholder: { margin: "4px 0 0", padding: "4px 10px", fontSize: 12, color: "#8c8c8c", fontStyle: "italic" },
};
