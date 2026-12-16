import React, { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import SubmissionFilePicker, { appendSubmissionFiles, missingRequiredFiles } from "../../../components/SubmissionFilePicker";

function Harness({ requiredFiles = [] }) {
  const [files, setFiles] = useState([]);
  return (
    <>
      <SubmissionFilePicker files={files} onChange={setFiles} requiredFiles={requiredFiles} />
      <span data-testid="picked">{files.map((f) => f.name).join(",")}</span>
    </>
  );
}

const fileInput = (container) => container.querySelector('input[type="file"]');

test("keeps every file when several are picked at once", async () => {
  const { container } = render(<Harness />);
  const a = new File(["class A {}"], "A.java");
  const b = new File(["class B {}"], "B.java");

  await userEvent.upload(fileInput(container), [a, b]);

  expect(screen.getByTestId("picked")).toHaveTextContent("A.java,B.java");
});

test("adds to earlier picks and replaces a file picked again", async () => {
  const { container } = render(<Harness />);
  await userEvent.upload(fileInput(container), [new File(["1"], "A.java"), new File(["1"], "B.java")]);
  await userEvent.upload(fileInput(container), [new File(["2"], "A.java"), new File(["1"], "C.java")]);

  expect(screen.getByTestId("picked")).toHaveTextContent("B.java,A.java,C.java");
});

test("flags required files missing from several", async () => {
  const { container } = render(<Harness requiredFiles={["Fraction.java", "FractionCalculator.java"]} />);
  await userEvent.upload(fileInput(container), [new File(["x"], "Fraction.java"), new File(["y"], "notes.txt")]);

  expect(screen.getByRole("alert")).toHaveTextContent("Still missing: FractionCalculator.java");
});

test("helpers", () => {
  const a = new File(["a"], "a.py");
  const b = new File(["b"], "b.py");
  expect(missingRequiredFiles([a], ["x.py"])).toEqual([]);
  expect(missingRequiredFiles([a, b], ["a.py", "x.py"])).toEqual(["x.py"]);
  expect(appendSubmissionFiles(new FormData(), [a]).get("file")).toBe(a);
  expect(appendSubmissionFiles(new FormData(), [a, b]).getAll("files")).toEqual([a, b]);
});
