# A5: Descriptive statistics (Jupyter notebook)

An example notebook assignment in the Gradescope autograder format. Students write four functions in `stats.ipynb` and upload the notebook.

| File | What it is |
|---|---|
| `A5.zip` | The autograder to upload in CodeAssist. Built from `autograder/`. |
| `autograder/` | Source of the zip: `setup.sh`, `run_autograder`, `grade_notebook.py` and `tests.py`. |
| `stats.ipynb` | Reference solution (20/20). |
| `stats_TEMPLATE.ipynb` | Starter notebook for students. It runs top to bottom and scores 2/20. |
| `Stats_Assignment_Text.txt` | The assignment handout. |

## Using it in CodeAssist

1. Create an assignment with file upload enabled and **Required File Name(s)** set to `stats.ipynb`. Notebooks are submitted by upload; the code editor shows a notebook read-only.
2. Upload `A5.zip` as the autograder. The first build installs `nbformat`, `nbclient` and `ipykernel`.
3. Students upload `stats.ipynb`. A file with another name but the `.ipynb` extension is renamed to `stats.ipynb`. A `.zip` containing the notebook also works.

The result page shows the submitted notebook (code, markdown and text outputs). AI feedback sees the code and markdown cells, never the outputs.

## How grading works

`grade_notebook.py`:

1. Finds the notebook in `/autograder/submission`.
2. Runs it top to bottom in a fresh kernel, like Restart & Run All, with a 30 second limit per cell. Passing is worth 2 points. A failing cell's error is shown to the student.
3. Loads the code cells into a module, skipping lines that start with `%` or `!` (IPython magics and shell commands), and runs the checks in `tests.py` against it. Each check has a 5 second limit.

Grading runs with no network and as an unprivileged user, like every CodeAssist autograder.

## Making your own notebook assignment

Copy `autograder/`, set `NOTEBOOK_NAME` in `grade_notebook.py`, and write `tests.py` as a list of `(name, points, check)` entries. Each `check(nb)` gets the notebook's code as a module and fails with `assert`. Then rebuild the zip from inside the folder (the zip must contain the files, not the folder):

```bash
cd backend/assignment-examples/A5/autograder
rm -f ../A5.zip && zip -q -X -r ../A5.zip setup.sh run_autograder grade_notebook.py tests.py
```

If you prefer [Otter-Grader](https://otter-grader.readthedocs.io/), install it in `setup.sh` and call it from `run_autograder`; CodeAssist only needs `/autograder/results/results.json`.

`test/unit/test_assignment_examples.py` fails if `A5.zip` and `autograder/` get out of sync or the points stop adding up to 20.
