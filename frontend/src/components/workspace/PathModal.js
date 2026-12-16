import React, { useEffect, useRef, useState } from "react";
import { Input, Modal, Typography } from "antd";
import { validateNewPath } from "./workspaceUtils";

/**
 * Asks for a file path (new file or rename) and validates it as the student types.
 *
 * Props: open, title, initialPath, files, ignorePath, onOk(path), onCancel()
 */
export default function PathModal({ open, title, initialPath = "", files, ignorePath = null, onOk, onCancel }) {
  const [value, setValue] = useState(initialPath);
  const inputRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    setValue(initialPath);
    // The modal moves focus to itself when it opens; take it back for the input.
    const timer = setTimeout(() => inputRef.current?.focus({ cursor: "end" }), 50);
    return () => clearTimeout(timer);
  }, [open, initialPath]);

  const error = value.trim() ? validateNewPath(value, files, ignorePath) : null;
  const canSubmit = value.trim() && !error;
  const submit = () => {
    if (canSubmit) onOk(value.trim().replace(/\\/g, "/").replace(/^\.\//, ""));
  };

  return (
    <Modal
      title={title}
      open={open}
      onOk={submit}
      onCancel={onCancel}
      okButtonProps={{ disabled: !canSubmit }}
      destroyOnClose
    >
      <Input
        ref={inputRef}
        aria-label="File path"
        placeholder="e.g. helpers.py or src/Main.java"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onPressEnter={(e) => {
          // Without this, the same Enter key "clicks" the New file button the
          // closing modal returns focus to, and the dialog opens again.
          e.preventDefault();
          submit();
        }}
        status={error ? "error" : undefined}
      />
      <Typography.Text type={error ? "danger" : "secondary"} style={{ display: "block", marginTop: 6, fontSize: 12 }}>
        {error || "Use / for folders. Letters, digits, '_', '.' and '-' only."}
      </Typography.Text>
    </Modal>
  );
}
