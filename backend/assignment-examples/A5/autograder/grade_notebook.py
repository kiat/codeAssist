"""Grades a Jupyter notebook submission and writes a Gradescope results.json.

1. Finds the student's notebook in /autograder/submission (also inside a
   folder, e.g. from an uploaded .zip).
2. Runs it top to bottom in a fresh kernel, like "Restart & Run All".
   Passing that is worth RUNS_POINTS.
3. Loads the code cells into a module (IPython magics and shell lines that
   start with % or ! are skipped) and runs the tests in tests.py against it.

To reuse this for another notebook assignment, change NOTEBOOK_NAME and
tests.py. Instructors who prefer Otter-Grader can install it in setup.sh and
call it from run_autograder instead.
"""
import glob
import json
import os
import re
import signal
import traceback
import types

import nbformat
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError, CellTimeoutError, DeadKernelError

import tests

SUBMISSION = "/autograder/submission"
RESULTS = "/autograder/results/results.json"
NOTEBOOK_NAME = "stats.ipynb"
CELL_TIMEOUT = 30
TEST_TIMEOUT = 5
RUNS_POINTS = 2
MAX_OUTPUT = 4000
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def find_notebook():
    exact = os.path.join(SUBMISSION, NOTEBOOK_NAME)
    if os.path.isfile(exact):
        return exact
    found = [
        p for p in glob.glob(os.path.join(SUBMISSION, "**", "*.ipynb"), recursive=True)
        if "__MACOSX" not in p and ".ipynb_checkpoints" not in p
    ]
    named = [p for p in found if os.path.basename(p) == NOTEBOOK_NAME]
    return (named or found or [None])[0]


def clean(text):
    return ANSI.sub("", str(text))[:MAX_OUTPUT]


def run_top_to_bottom(notebook, workdir):
    """(passed, message) for running every cell in a fresh kernel."""
    client = NotebookClient(
        notebook,
        timeout=CELL_TIMEOUT,
        kernel_name="python3",
        resources={"metadata": {"path": workdir}},
    )
    try:
        client.execute()
        return True, "The notebook ran from top to bottom without errors."
    except CellTimeoutError:
        return False, f"A cell ran for more than {CELL_TIMEOUT} seconds."
    except CellExecutionError as exc:
        return False, "A cell raised an error when the notebook ran top to bottom:\n" + clean(exc)
    except DeadKernelError:
        return False, "The notebook's kernel stopped (it may have used too much memory)."


def code_cells_as_module(notebook):
    lines = []
    for cell in notebook.cells:
        if cell.cell_type != "code":
            continue
        for line in cell.source.splitlines():
            stripped = line.lstrip()
            lines.append("" if stripped.startswith(("%", "!")) else line)
        lines.append("")
    module = types.ModuleType("student_notebook")
    exec(compile("\n".join(lines), "student_notebook", "exec"), module.__dict__)
    return module


class TestTimeout(Exception):
    pass


def _alarm(signum, frame):
    raise TestTimeout()


def result(name, score, max_score, output=""):
    return {
        "name": name,
        "score": score,
        "max_score": max_score,
        "status": "passed" if score == max_score else "failed",
        "output": clean(output),
        "visibility": "visible",
    }


def fail_everything(reason):
    entries = [result("Notebook runs top to bottom", 0, RUNS_POINTS, reason)]
    entries += [result(name, 0, points, reason) for name, points, _ in tests.TESTS]
    return entries


def grade():
    path = find_notebook()
    if path is None:
        return fail_everything(f"No notebook found. Submit {NOTEBOOK_NAME}.")
    try:
        notebook = nbformat.read(path, as_version=4)
    except Exception as exc:
        return fail_everything(f"{os.path.basename(path)} is not a valid notebook: {exc}")

    passed, message = run_top_to_bottom(nbformat.from_dict(json.loads(json.dumps(notebook))), os.path.dirname(path))
    entries = [result("Notebook runs top to bottom", RUNS_POINTS if passed else 0, RUNS_POINTS, message)]

    signal.signal(signal.SIGALRM, _alarm)
    cwd = os.getcwd()
    try:
        os.chdir(os.path.dirname(path))
        signal.alarm(CELL_TIMEOUT)
        module = code_cells_as_module(notebook)
        signal.alarm(0)
    except TestTimeout:
        return entries + [result(n, 0, p, "Loading your code cells took too long.") for n, p, _ in tests.TESTS]
    except BaseException:
        signal.alarm(0)
        reason = "Your code cells raised an error when loaded:\n" + traceback.format_exc(limit=3)
        return entries + [result(n, 0, p, reason) for n, p, _ in tests.TESTS]
    finally:
        os.chdir(cwd)

    for name, points, check in tests.TESTS:
        try:
            signal.alarm(TEST_TIMEOUT)
            check(module)
            signal.alarm(0)
            entries.append(result(name, points, points))
        except TestTimeout:
            entries.append(result(name, 0, points, f"Took more than {TEST_TIMEOUT} seconds."))
        except AssertionError as exc:
            signal.alarm(0)
            entries.append(result(name, 0, points, str(exc) or "Wrong answer."))
        except BaseException as exc:
            signal.alarm(0)
            entries.append(result(name, 0, points, f"{type(exc).__name__}: {exc}"))
    return entries


def main():
    entries = grade()
    with open(RESULTS, "w") as f:
        json.dump({
            "score": sum(e["score"] for e in entries),
            "visibility": "visible",
            "tests": entries,
        }, f)


if __name__ == "__main__":
    main()
