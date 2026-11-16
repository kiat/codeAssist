import React, { useRef } from "react";
import { Upload } from "antd";
import { InboxOutlined } from "@ant-design/icons";

/**
 * Required names still missing from a multi-file pick. One file is always
 * fine: the backend renames it to a single required name, and a .zip is
 * checked by the autograder.
 */
export function missingRequiredFiles(files, required = []) {
  if (files.length <= 1) return [];
  return required.filter((name) => !files.some((f) => f.name === name));
}

/** Adds the picked files to a FormData: one as "file", several as "files". */
export function appendSubmissionFiles(formData, files) {
  if (files.length === 1) {
    formData.append("file", files[0]);
  } else {
    files.forEach((f) => formData.append("files", f));
  }
  return formData;
}

/**
 * Drag-and-drop picker for one or more submission files.
 *
 * Props: files (File[]), onChange(File[]), requiredFiles (string[]), text
 */
export default function SubmissionFilePicker({ files, onChange, requiredFiles = [], text }) {
  const fileList = files.map((f) => ({ uid: f.uid || f.name, name: f.name, status: "done", originFileObj: f }));
  const missing = missingRequiredFiles(files, requiredFiles);
  // antd calls beforeUpload once per file before the parent re-renders, so
  // several files picked at once must build on each other, not on `files`.
  const latest = useRef(files);
  latest.current = files;

  return (
    <>
      <Upload.Dragger
        name="file"
        multiple
        accept={requiredFiles.length === 1 ? requiredFiles[0].slice(requiredFiles[0].lastIndexOf(".")) : undefined}
        fileList={fileList}
        beforeUpload={(file) => {
          // Picking a file with the same name again replaces the earlier one.
          const next = [...latest.current.filter((f) => f.name !== file.name), file];
          latest.current = next;
          onChange(next);
          return false; // Upload on submit, not now
        }}
        onRemove={(entry) => {
          const next = latest.current.filter((f) => f.name !== entry.name);
          latest.current = next;
          onChange(next);
          return false;
        }}
      >
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">{text || "Click or drag files to this area to upload"}</p>
        {requiredFiles.length === 1 && (
          <p className="ant-upload-hint">Your file will be submitted as {requiredFiles[0]}</p>
        )}
        {requiredFiles.length > 1 && (
          <p className="ant-upload-hint">
            Required files: {requiredFiles.join(", ")}. Choose all of them, or one .zip that contains them.
          </p>
        )}
        {requiredFiles.length === 0 && <p className="ant-upload-hint">Choose one file, several files, or a .zip.</p>}
      </Upload.Dragger>
      {missing.length > 0 && (
        <p role="alert" style={{ color: "#cf1322", margin: "8px 0 0" }}>
          Still missing: {missing.join(", ")}
        </p>
      )}
    </>
  );
}
