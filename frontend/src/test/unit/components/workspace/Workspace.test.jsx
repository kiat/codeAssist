import React, { useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import Workspace from "../../../../components/workspace/Workspace";

// The real component with state, so file operations can be checked end to end.
function Harness({ initialFiles, requiredFiles = [], savedFiles, onChange = () => {} }) {
  const [files, setFiles] = useState(initialFiles);
  const [activePath, setActivePath] = useState(initialFiles[0].path);
  return (
    <>
      <Workspace
        files={files}
        onFilesChange={(next) => {
          setFiles(next);
          onChange(next);
        }}
        activePath={activePath}
        onActivePathChange={setActivePath}
        savedFiles={savedFiles ?? initialFiles}
        requiredFiles={requiredFiles}
        onSave={() => {}}
        onRun={() => {}}
        onSubmit={() => {}}
        onRequestFeedback={() => {}}
        onOpenHistory={() => {}}
      />
      <span data-testid="state">{JSON.stringify({ files, activePath })}</span>
    </>
  );
}

const state = () => JSON.parse(screen.getByTestId("state").textContent);
const editor = () => screen.getByTestId("monaco-editor");

const twoFiles = [
  { path: "main.py", content: "import helper" },
  { path: "helper.py", content: "X = 1" },
];

test("shows the active file with its language and switches files from the explorer", () => {
  render(<Harness initialFiles={twoFiles} />);

  expect(editor()).toHaveValue("import helper");
  expect(editor()).toHaveAttribute("data-language", "python");

  fireEvent.click(screen.getByTestId("file-helper.py"));

  expect(editor()).toHaveValue("X = 1");
  expect(state().activePath).toBe("helper.py");
  expect(screen.getAllByRole("tab").map((t) => t.getAttribute("title"))).toEqual(["main.py", "helper.py"]);
});

test("editing changes only the active file and marks it unsaved", () => {
  render(<Harness initialFiles={twoFiles} />);

  fireEvent.change(editor(), { target: { value: "import helper\nprint(helper.X)" } });

  expect(state().files).toEqual([
    { path: "main.py", content: "import helper\nprint(helper.X)" },
    { path: "helper.py", content: "X = 1" },
  ]);
  expect(within(screen.getByTestId("file-main.py")).getByLabelText("unsaved")).toBeInTheDocument();
  expect(within(screen.getByTestId("file-helper.py")).queryByLabelText("unsaved")).toBeNull();
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
});

test("creates a new file in a folder and opens it", async () => {
  render(<Harness initialFiles={twoFiles} />);

  fireEvent.click(screen.getByLabelText("New file"));
  await userEvent.type(screen.getByLabelText("File path"), "src/Main.java");
  fireEvent.click(screen.getByRole("button", { name: "OK" }));

  await waitFor(() => expect(state().activePath).toBe("src/Main.java"));
  expect(state().files).toContainEqual({ path: "src/Main.java", content: "" });
  expect(editor()).toHaveAttribute("data-language", "java");
  expect(screen.getByText("src")).toBeInTheDocument();
});

test("rejects an invalid or duplicate name", async () => {
  render(<Harness initialFiles={twoFiles} />);

  fireEvent.click(screen.getByLabelText("New file"));
  const input = screen.getByLabelText("File path");

  await userEvent.type(input, "../evil.py");
  expect(screen.getByText("'..' is not allowed in a path")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "OK" })).toBeDisabled();

  await userEvent.clear(input);
  await userEvent.type(input, "helper.py");
  expect(screen.getByText("helper.py already exists")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "OK" })).toBeDisabled();
});

test("renames a file and keeps it open", async () => {
  render(<Harness initialFiles={twoFiles} />);
  fireEvent.click(screen.getByTestId("file-helper.py"));

  fireEvent.click(screen.getByLabelText("Rename helper.py"));
  const input = screen.getByLabelText("File path");
  await userEvent.clear(input);
  await userEvent.type(input, "utils.py");
  fireEvent.click(screen.getByRole("button", { name: "OK" }));

  await waitFor(() => expect(state().activePath).toBe("utils.py"));
  expect(state().files.map((f) => f.path)).toEqual(["main.py", "utils.py"]);
  expect(screen.getAllByRole("tab").map((t) => t.getAttribute("title"))).toEqual(["main.py", "utils.py"]);
});

test("deletes a file after confirming", async () => {
  render(<Harness initialFiles={twoFiles} />);
  fireEvent.click(screen.getByTestId("file-helper.py"));

  fireEvent.click(screen.getByLabelText("Delete helper.py"));
  fireEvent.click(await screen.findByRole("button", { name: "Delete" }));

  await waitFor(() => expect(state().files.map((f) => f.path)).toEqual(["main.py"]));
  expect(state().activePath).toBe("main.py");
});

test("required files are pinned: no rename or delete", () => {
  render(<Harness initialFiles={twoFiles} requiredFiles={["main.py"]} />);

  expect(within(screen.getByTestId("file-main.py")).getByLabelText("required file")).toBeInTheDocument();
  expect(screen.queryByLabelText("Rename main.py")).toBeNull();
  expect(screen.queryByLabelText("Delete main.py")).toBeNull();
  expect(screen.getByLabelText("Rename helper.py")).toBeInTheDocument();
});

test("closing a tab switches to another open tab", () => {
  render(<Harness initialFiles={twoFiles} />);
  fireEvent.click(screen.getByTestId("file-helper.py"));

  fireEvent.click(screen.getByLabelText("Close helper.py"));

  expect(state().activePath).toBe("main.py");
  expect(screen.getAllByRole("tab").map((t) => t.getAttribute("title"))).toEqual(["main.py"]);
});

test("a notebook opens read-only with a pointer to file upload", () => {
  const notebook = JSON.stringify({ cells: [{ cell_type: "code", source: "x = 1", outputs: [] }] });
  render(<Harness initialFiles={[{ path: "stats.ipynb", content: notebook }]} />);

  expect(screen.queryByTestId("monaco-editor")).toBeNull();
  expect(screen.getByText("Notebooks are read-only here")).toBeInTheDocument();
  expect(screen.getByTestId("notebook-view")).toHaveTextContent("x = 1");
});
