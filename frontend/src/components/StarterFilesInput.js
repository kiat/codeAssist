import React from "react";
import { Button, List, Typography, Upload, message } from "antd";
import { DeleteOutlined, UploadOutlined } from "@ant-design/icons";
import { normalizePath } from "./workspace/workspaceUtils";

const MAX_STARTER_FILE_BYTES = 200 * 1000;

/**
 * Instructor-chosen starter files, read in the browser as text.
 * Works as an antd Form.Item control: value is [{ path, content }].
 */
export default function StarterFilesInput({ value = [], onChange }) {
  const files = Array.isArray(value) ? value : [];

  const addFile = async (file) => {
    let path;
    try {
      path = normalizePath(file.name);
    } catch (err) {
      message.error(`${file.name}: ${err.message}`);
      return false;
    }
    if (file.size > MAX_STARTER_FILE_BYTES) {
      message.error(`${file.name} is larger than 200 KB`);
      return false;
    }
    const content = await file.text();
    onChange?.([...files.filter((f) => f.path !== path), { path, content }]);
    return false; // Keep it in the form; it is saved with the assignment
  };

  return (
    <div>
      <Upload multiple showUploadList={false} beforeUpload={addFile} accept=".py,.java,.txt,.md,.csv,.json,.ipynb">
        <Button icon={<UploadOutlined />}>Add starter files</Button>
      </Upload>
      {files.length > 0 && (
        <List
          size="small"
          style={{ marginTop: 8 }}
          bordered
          dataSource={files}
          renderItem={(f) => (
            <List.Item
              actions={[
                <Button
                  key="remove"
                  type="text"
                  size="small"
                  aria-label={`Remove ${f.path}`}
                  icon={<DeleteOutlined />}
                  onClick={() => onChange?.(files.filter((x) => x.path !== f.path))}
                />,
              ]}
            >
              <Typography.Text code>{f.path}</Typography.Text>
              <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                {f.content.split("\n").length} lines
              </Typography.Text>
            </List.Item>
          )}
        />
      )}
    </div>
  );
}
