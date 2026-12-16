import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TestResultsDisplay from "../../../../pages/result/TestResultsDisplay";
import { GlobalContext } from "../../../../App";

jest.mock("../../../../pages/result/StudentInfoPanel", () => () => (
  <div data-testid="student-info-panel" />
));

const mockNavigate = jest.fn();

jest.mock("react-router-dom", () => ({
  ...jest.requireActual("react-router-dom"),
  useNavigate: () => mockNavigate,
  useParams: () => ({ submissionId: "submission-1" }),
}));

describe("TestResultsDisplay AI feedback", () => {
  beforeEach(() => {
    global.fetch = jest.fn().mockResolvedValue({
      json: () => Promise.resolve({ score: 10 }),
    });
  });

  afterEach(() => {
    jest.clearAllMocks();
  });

  it("shows AI insights and success state when there are no line annotations", async () => {
    const user = userEvent.setup();
    const data = {
      score: 10,
      results: { tests: [] },
      student_code_file: "def add(a, b):\n    return a + b\n",
      file_name: "student.py",
      ai_feedback: JSON.stringify({
        insights: [
          "Overall Summary: The submission passes the available tests.",
          "Improvement Suggestion: Consider edge cases around invalid input.",
        ],
        annotations: [],
      }),
    };

    render(
      <GlobalContext.Provider value={{ userInfo: { id: "user-1" }, courseInfo: {} }}>
        <TestResultsDisplay
          viewMode="Code"
          assignmentName="Calculator"
          studentName="Ada Lovelace"
          score={10}
          totalPoints={10}
          data={data}
          aiFeedbackEnabled
        />
      </GlobalContext.Provider>
    );

    await user.click(await screen.findByText("student.py"));

    expect(await screen.findByText("AI Feedback Summary")).toBeInTheDocument();
    expect(
      screen.getByText("Overall Summary: The submission passes the available tests.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Improvement Suggestion: Consider edge cases around invalid input.")
    ).toBeInTheDocument();
    expect(screen.getByText("AI Feedback Ready")).toBeInTheDocument();
    expect(screen.getByText("No line-by-line annotations")).toBeInTheDocument();

    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
  });

  it("shows a pending message instead of results when grades are held", async () => {
    const data = {
      score: null,
      results: null,
      grades_visible: false,
      student_code_file: "def add(a, b):\n    return a + b\n",
      file_name: "student.py",
      ai_feedback: null,
    };

    render(
      <GlobalContext.Provider value={{ userInfo: { id: "user-1" }, courseInfo: {} }}>
        <TestResultsDisplay
          viewMode="Results"
          assignmentName="Calculator"
          studentName="Ada Lovelace"
          score={null}
          totalPoints={10}
          data={data}
          aiFeedbackEnabled={false}
        />
      </GlobalContext.Provider>
    );

    expect(await screen.findByText("Grade pending")).toBeInTheDocument();
    expect(
      screen.getByText(/haven't been published yet/)
    ).toBeInTheDocument();
    expect(screen.queryByText("Autograder Results")).toBeNull();
  });

  it("shows each file of a multi-file submission in its own panel", async () => {
    const user = userEvent.setup();
    const data = {
      score: 20,
      results: { tests: [] },
      student_code_file: "File: Fraction.java\n```\nclass Fraction {}\n```",
      file_name: "submission.zip",
      source_files: [
        { path: "Fraction.java", content: "class Fraction {}" },
        { path: "FractionCalculator.java", content: "class FractionCalculator {}" },
        { path: "data.bin", content: null },
      ],
    };

    render(
      <GlobalContext.Provider value={{ userInfo: { id: "user-1" }, courseInfo: {} }}>
        <TestResultsDisplay viewMode="Code" score={20} totalPoints={20} data={data} />
      </GlobalContext.Provider>
    );

    expect(await screen.findByText("All 3 files (with AI annotations)")).toBeInTheDocument();
    await user.click(screen.getByText("FractionCalculator.java"));
    expect(await screen.findByTestId("source-FractionCalculator.java")).toHaveTextContent("class FractionCalculator {}");
    await user.click(screen.getByText("data.bin"));
    expect(await screen.findByText("This file is not text, so it cannot be shown here.")).toBeInTheDocument();
  });

  it("shows a notebook submission as cells, not JSON", async () => {
    const user = userEvent.setup();
    const notebook = JSON.stringify({ cells: [{ cell_type: "code", source: "def mean(xs): pass", outputs: [] }] });
    const data = {
      score: 2,
      results: { tests: [] },
      student_code_file: notebook,
      file_name: "stats.ipynb",
      source_files: [{ path: "stats.ipynb", content: notebook }],
    };

    render(
      <GlobalContext.Provider value={{ userInfo: { id: "user-1" }, courseInfo: {} }}>
        <TestResultsDisplay viewMode="Code" score={2} totalPoints={20} data={data} />
      </GlobalContext.Provider>
    );

    await user.click(await screen.findByText("stats.ipynb"));
    expect(await screen.findByTestId("notebook-view")).toHaveTextContent("def mean(xs): pass");
    expect(screen.queryByText(/"cell_type"/)).toBeNull();
  });
});
