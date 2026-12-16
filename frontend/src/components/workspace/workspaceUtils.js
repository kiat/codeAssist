// Helpers for a multi-file workspace: a list of { path, content }.
// The path rules mirror backend/util/workspace.py::normalize_path, so the
// editor rejects a name before the server would.

const NAME_RE = /^[A-Za-z0-9_][A-Za-z0-9_.-]*$/;
const MAX_NAME_LENGTH = 100;
const MAX_DEPTH = 8;

const LANGUAGES = {
  py: "python",
  java: "java",
  js: "javascript",
  ts: "typescript",
  json: "json",
  md: "markdown",
  c: "c",
  h: "c",
  cpp: "cpp",
  cc: "cpp",
  hpp: "cpp",
  go: "go",
  rs: "rust",
  xml: "xml",
  yml: "yaml",
  yaml: "yaml",
  csv: "plaintext",
  txt: "plaintext",
};

export function extensionOf(path) {
  const name = (path || "").split("/").pop();
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
}

export function languageForPath(path) {
  return LANGUAGES[extensionOf(path)] || "plaintext";
}

export function baseName(path) {
  return (path || "").split("/").pop();
}

/** Normalized path, or throws Error with a message to show the student. */
export function normalizePath(path) {
  const cleaned = (path || "").trim().replace(/\\/g, "/");
  if (!cleaned) throw new Error("Enter a file name");
  if (cleaned.startsWith("/")) throw new Error("Use a relative path, like src/Main.java");
  const parts = cleaned.split("/").filter((p) => p !== "" && p !== ".");
  if (!parts.length) throw new Error("Enter a file name");
  if (parts.length > MAX_DEPTH) throw new Error("That folder path is nested too deeply");
  for (const part of parts) {
    if (part === "..") throw new Error("'..' is not allowed in a path");
    if (part.length > MAX_NAME_LENGTH || !NAME_RE.test(part)) {
      throw new Error(`"${part}" can only use letters, digits, '_', '.' and '-'`);
    }
  }
  return parts.join("/");
}

/** Error message for a new or renamed path, or null if it is fine. */
export function validateNewPath(path, files, ignorePath = null) {
  let normalized;
  try {
    normalized = normalizePath(path);
  } catch (err) {
    return err.message;
  }
  if (!extensionOf(normalized)) return "Add an extension, like .py or .java";
  const lower = normalized.toLowerCase();
  for (const file of files) {
    if (file.path === ignorePath) continue;
    const other = file.path.toLowerCase();
    if (other === lower) return `${normalized} already exists`;
    if (other.startsWith(lower + "/") || lower.startsWith(other + "/")) {
      return `${normalized} clashes with ${file.path}`;
    }
  }
  return null;
}

/**
 * Adds an empty file for each required name the workspace is missing. Required
 * files must be at the top level (the autograder looks there), so a copy in a
 * folder doesn't count.
 */
export function ensureRequiredFiles(files, required = []) {
  const present = new Set(files.map((f) => f.path));
  const missing = required.filter((name) => !present.has(name));
  return missing.length ? [...files, ...missing.map((path) => ({ path, content: "" }))] : files;
}

/**
 * The workspace a draft holds, including drafts saved before multi-file
 * support. An old single-file draft for an assignment with one required name
 * is shown under that name, as the single-file editor did.
 */
export function filesFromDraft(draft, required = []) {
  if (!draft) return null;
  if (Array.isArray(draft.files) && draft.files.length) {
    return draft.files.map((f) => ({ path: f.path, content: f.content ?? "" }));
  }
  if (typeof draft.content === "string") {
    const path = required.length === 1 ? required[0] : draft.file_name || "solution.py";
    return [{ path, content: draft.content }];
  }
  return null;
}

/**
 * Files a student starts with before their first draft. `defaultFile` is a
 * file name, or { path, content } for a default with a template.
 */
export function starterFiles(assignment, defaultFile) {
  if (Array.isArray(assignment?.starter_files) && assignment.starter_files.length) {
    return assignment.starter_files.map((f) => ({ path: f.path, content: f.content ?? "" }));
  }
  const required = assignment?.submission_files || [];
  if (required.length) return required.map((path) => ({ path, content: "" }));
  return [typeof defaultFile === "string" ? { path: defaultFile, content: "" } : { ...defaultFile }];
}

/** Same files with the same contents, ignoring order. */
export function sameFiles(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  const byPath = new Map(b.map((f) => [f.path, f.content]));
  return a.every((f) => byPath.has(f.path) && byPath.get(f.path) === f.content);
}

/** Sorted for the explorer: folders first, then by path. */
export function sortForExplorer(files) {
  return [...files].sort((x, y) => {
    const xDepth = x.path.split("/").length;
    const yDepth = y.path.split("/").length;
    const xDir = x.path.split("/").slice(0, -1).join("/");
    const yDir = y.path.split("/").slice(0, -1).join("/");
    if (xDir !== yDir) {
      if (!xDir) return 1;
      if (!yDir) return -1;
      return xDir.localeCompare(yDir);
    }
    if (xDepth !== yDepth) return yDepth - xDepth;
    return x.path.localeCompare(y.path);
  });
}

/** All files as one text block, the format the backend uses for zip sources. */
export function filesAsText(files) {
  return files.map((f) => `File: ${f.path}\n\`\`\`\n${f.content}\n\`\`\``).join("\n\n");
}
