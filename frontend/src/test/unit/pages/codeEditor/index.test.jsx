import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { Modal } from "antd";
import CodeEditorPage from "../../../../pages/codeEditor";
import { GlobalContext } from "../../../../App";
import { getAssignment, getExtension } from "../../../../services/assignment";
import { aiChat, getLatestDraft, runCode, saveCodeDraft, submitCode } from "../../../../services/submission";

const mockNavigate = jest.fn();
jest.mock("react-router-dom", () => ({
  useParams: () => ({ assignmentId: "asgn-1" }),
  useNavigate: () => mockNavigate,
}));

jest.mock("../../../../services/assignment", () => ({
  getAssignment: jest.fn(),
  getExtension: jest.fn(),
}));

jest.mock("../../../../services/submission", () => ({
  aiChat: jest.fn(),
  saveCodeDraft: jest.fn(),
  getLatestDraft: jest.fn(),
  submitCode: jest.fn(),
  runCode: jest.fn(),
}));

// Stand-in workspace that exposes the props the page passes down.
jest.mock("../../../../components/workspace/Workspace", () => (props) => (
  <div>
    <span data-testid="files">{JSON.stringify(props.files)}</span>
    <span data-testid="active">{props.activePath}</span>
    <span data-testid="required">{JSON.stringify(props.requiredFiles)}</span>
    <button onClick={() => props.onFilesChange([...props.files, { path: "helper.py", content: "X = 1" }])}>
      add helper
    </button>
    <button onClick={() => props.onActivePathChange("helper.py")}>open helper</button>
    <button onClick={props.onSave}>save</button>
    <button onClick={props.onRun}>run</button>
    <button onClick={props.onSubmit}>submit</button>
  </div>
));

let mockChatProps;
jest.mock("../../../../components/AIChatPanel", () =>
  require("react").forwardRef((props, ref) => {
    mockChatProps = props;
    return null;
  })
);

let mockHistoryProps;
jest.mock("../../../../components/VersionHistoryModal", () => (props) => {
  mockHistoryProps = props;
  return null;
});

const renderPage = () =>
  render(
    <GlobalContext.Provider value={{ userInfo: { id: "stu-1" }, courseInfo: {} }}>
      <CodeEditorPage />
    </GlobalContext.Provider>
  );

const assignment = (overrides = {}) => ({
  data: { name: "A2", due_date: null, late_submission: false, ...overrides },
});

const shownFiles = () => JSON.parse(screen.getByTestId("files").textContent);

beforeEach(() => {
  jest.clearAllMocks();
  getExtension.mockResolvedValue({ data: {} });
  saveCodeDraft.mockResolvedValue({ data: { id: "draft-2" } });
  submitCode.mockResolvedValue({ data: { submissionID: "sub-1" } });
  runCode.mockResolvedValue({ data: { output: "ok", passed: true, tests: [] } });
  jest.spyOn(Modal, "confirm").mockImplementation(({ onOk }) => onOk());
});

afterEach(() => {
  Modal.confirm.mockRestore();
});

test("an old single-file draft opens under the instructor's required name", async () => {
  getAssignment.mockResolvedValue(assignment({ submission_files: ["spiral.py"] }));
  getLatestDraft.mockResolvedValue({ data: { id: "d1", content: "x = 1", file_name: "old.py" } });

  renderPage();

  await waitFor(() => expect(shownFiles()).toEqual([{ path: "spiral.py", content: "x = 1" }]));
  expect(JSON.parse(screen.getByTestId("required").textContent)).toEqual(["spiral.py"]);

  await act(async () => {
    fireEvent.click(screen.getByText("submit"));
  });
  expect(submitCode).toHaveBeenCalledWith(
    expect.objectContaining({ files: [{ path: "spiral.py", content: "x = 1" }] })
  );
});

test("restores the draft's files so every resubmit sends them", async () => {
  const files = [
    { path: "spiral.py", content: "from helper import X" },
    { path: "helper.py", content: "X = 1" },
  ];
  getAssignment.mockResolvedValue(assignment());
  getLatestDraft.mockResolvedValue({ data: { id: "d1", content: files[0].content, file_name: "spiral.py", files } });

  renderPage();

  await waitFor(() => expect(shownFiles()).toEqual(files));
  for (let i = 0; i < 2; i += 1) {
    await act(async () => {
      fireEvent.click(screen.getByText("submit"));
    });
  }
  expect(submitCode).toHaveBeenCalledTimes(2);
  submitCode.mock.calls.forEach(([payload]) => expect(payload.files).toEqual(files));
});

test("falls back to the assignment-name default on a first visit", async () => {
  getAssignment.mockResolvedValue(assignment({ name: "Lab 3" }));
  getLatestDraft.mockResolvedValue({ data: null });

  renderPage();

  await waitFor(() => expect(shownFiles()).toEqual([{ path: "lab_3.py", content: "" }]));
});

test("a first visit starts from the instructor's starter files plus any missing required file", async () => {
  getAssignment.mockResolvedValue(
    assignment({
      submission_files: ["Fraction.java", "FractionCalculator.java"],
      starter_files: [{ path: "Fraction.java", content: "public class Fraction {}" }],
    })
  );
  getLatestDraft.mockResolvedValue({ data: null, message: "No drafts found" });

  renderPage();

  await waitFor(() =>
    expect(shownFiles()).toEqual([
      { path: "Fraction.java", content: "public class Fraction {}" },
      { path: "FractionCalculator.java", content: "" },
    ])
  );
  expect(screen.getByTestId("active")).toHaveTextContent("Fraction.java");
});

test("saving sends the whole workspace, including new files", async () => {
  getAssignment.mockResolvedValue(assignment());
  getLatestDraft.mockResolvedValue({ data: { id: "d1", content: "import helper", file_name: "main.py" } });

  renderPage();
  await waitFor(() => expect(shownFiles()).toHaveLength(1));

  fireEvent.click(screen.getByText("add helper"));
  await act(async () => {
    fireEvent.click(screen.getByText("save"));
  });

  expect(saveCodeDraft).toHaveBeenCalledWith(
    expect.objectContaining({
      files: [
        { path: "main.py", content: "import helper" },
        { path: "helper.py", content: "X = 1" },
      ],
      auto_saved: false,
    })
  );
});

test("run sends every file and runs the open one", async () => {
  getAssignment.mockResolvedValue(assignment());
  getLatestDraft.mockResolvedValue({ data: { id: "d1", content: "print(1)", file_name: "main.py" } });

  renderPage();
  await waitFor(() => expect(shownFiles()).toHaveLength(1));

  fireEvent.click(screen.getByText("add helper"));
  fireEvent.click(screen.getByText("open helper"));
  await act(async () => {
    fireEvent.click(screen.getByText("run"));
  });

  expect(runCode).toHaveBeenCalledWith(
    expect.objectContaining({
      entry_point: "helper.py",
      files: expect.arrayContaining([expect.objectContaining({ path: "main.py" })]),
    })
  );
});

test("AI chat sends the files, not one code string", async () => {
  getAssignment.mockResolvedValue(assignment());
  getLatestDraft.mockResolvedValue({ data: { id: "d1", content: "print(1)", file_name: "main.py" } });
  aiChat.mockResolvedValue({ data: { reply: "hi" } });

  renderPage();
  await waitFor(() => expect(shownFiles()).toHaveLength(1));

  expect(mockChatProps.code).toContain("File: main.py");
  await act(async () => {
    await mockChatProps.onSendMessage("help", mockChatProps.code, "p1");
  });
  expect(aiChat).toHaveBeenCalledWith(
    expect.objectContaining({ files: [{ path: "main.py", content: "print(1)" }], prompt_id: "p1" })
  );
});

test("restoring a version brings back all of its files", async () => {
  getAssignment.mockResolvedValue(assignment({ submission_files: ["main.py"] }));
  getLatestDraft.mockResolvedValue({ data: { id: "d1", content: "new", file_name: "main.py" } });

  renderPage();
  await waitFor(() => expect(shownFiles()).toHaveLength(1));

  act(() => {
    mockHistoryProps.onSelectVersion({
      content: "old",
      file_name: "main.py",
      files: [
        { path: "main.py", content: "old" },
        { path: "util.py", content: "u" },
      ],
    });
  });

  expect(shownFiles()).toEqual([
    { path: "main.py", content: "old" },
    { path: "util.py", content: "u" },
  ]);
});

test("a Java assignment with no starter or required files opens Main.java with a main method", async () => {
  getAssignment.mockResolvedValue(assignment({ language: "java" }));
  getLatestDraft.mockResolvedValue({ data: null });

  renderPage();

  await waitFor(() => expect(shownFiles()).toHaveLength(1));
  const [file] = shownFiles();
  expect(file.path).toBe("Main.java");
  expect(file.content).toContain("public static void main(String[] args)");
});
