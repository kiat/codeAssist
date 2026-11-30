import React from "react";
import { render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import NotebookView, { parseNotebook } from "../../../components/NotebookView";

const notebook = {
  metadata: { language_info: { name: "python" } },
  cells: [
    { cell_type: "markdown", source: ["# Title\n", "<img src=x onerror=alert(1)>"] },
    {
      cell_type: "code",
      execution_count: 3,
      source: "print(mean([1, 2]))",
      outputs: [
        { output_type: "stream", name: "stdout", text: ["1.5\n"] },
        { output_type: "display_data", data: { "image/png": "iVBOR", "text/html": "<b>x</b>" } },
        { output_type: "execute_result", data: { "text/plain": "'done'" } },
        {
          output_type: "error",
          ename: "ZeroDivisionError",
          evalue: "division by zero",
          traceback: ["\u001b[0;31mZeroDivisionError\u001b[0m: division by zero"],
        },
      ],
    },
    { cell_type: "raw", source: "hidden" },
  ],
};

test("shows markdown as text, code, and text outputs", () => {
  const { container } = render(<NotebookView source={JSON.stringify(notebook)} />);

  expect(screen.getAllByTestId("markdown-cell")[0]).toHaveTextContent("# Title <img src=x onerror=alert(1)>");
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText("In [3]:")).toBeInTheDocument();
  expect(screen.getByLabelText("python code")).toHaveTextContent("print(mean([1, 2]))");
  expect(screen.getByText("1.5")).toBeInTheDocument();
  expect(screen.getByText("[image/png, text/html output not shown]")).toBeInTheDocument();
  expect(screen.getByText("'done'")).toBeInTheDocument();
  expect(screen.getByText("ZeroDivisionError: division by zero")).toBeInTheDocument();
  expect(screen.queryByText("hidden")).toBeNull();
});

test("can hide outputs", () => {
  render(<NotebookView source={notebook} showOutputs={false} />);
  expect(screen.queryByText("1.5")).toBeNull();
});

test("explains a file that is not a notebook", () => {
  render(<NotebookView source="not json" />);
  expect(screen.getByText("This file is not a valid Jupyter notebook.")).toBeInTheDocument();
  expect(parseNotebook('{"cells": 3}')).toBeNull();
});
