"""Keeps the A4 Java example's autograder zip in sync with its source folder."""
import os
import re
import stat
import zipfile

A4_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "assignment-examples", "A4")
SOURCE_DIR = os.path.join(A4_DIR, "autograder")
ZIP_PATH = os.path.join(A4_DIR, "A4.zip")


def _source_files():
    files = {}
    for root, _, names in os.walk(SOURCE_DIR):
        for name in names:
            if name == ".DS_Store":
                continue
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                files[os.path.relpath(path, SOURCE_DIR).replace(os.sep, "/")] = f.read()
    return files


def test_a4_zip_matches_autograder_folder():
    with zipfile.ZipFile(ZIP_PATH) as zf:
        zipped = {info.filename: zf.read(info) for info in zf.infolist() if not info.is_dir()}

    assert zipped == _source_files(), "Rebuild A4.zip from autograder/ (see A4/README.md)"


def test_a4_scripts_are_executable_and_at_zip_root():
    with zipfile.ZipFile(ZIP_PATH) as zf:
        for name in ("setup.sh", "run_autograder"):
            mode = zf.getinfo(name).external_attr >> 16
            assert mode & stat.S_IXUSR, f"{name} must be executable in A4.zip"


def test_a4_total_points_matches_tests():
    with open(os.path.join(SOURCE_DIR, "run_autograder")) as f:
        total = float(re.search(r"^TOTAL_POINTS=(\d+(?:\.\d+)?)$", f.read(), re.M).group(1))

    points = 0.0
    tests_dir = os.path.join(SOURCE_DIR, "src", "tests")
    for name in os.listdir(tests_dir):
        with open(os.path.join(tests_dir, name)) as f:
            source = f.read()
        annotated = re.findall(r"@GradedTest\([^)]*points\s*=\s*(\d+(?:\.\d+)?)", source)
        assert len(annotated) == source.count("@Test("), f"every test in {name} needs @GradedTest points"
        points += sum(float(p) for p in annotated)

    assert points == total


# ---------------------------------------------------------------------------
# A5: Jupyter notebook example
# ---------------------------------------------------------------------------

A5_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "assignment-examples", "A5")
A5_SOURCE = os.path.join(A5_DIR, "autograder")
A5_ZIP = os.path.join(A5_DIR, "A5.zip")


def _folder_files(folder):
    files = {}
    for root, _, names in os.walk(folder):
        for name in names:
            if name == ".DS_Store" or "__pycache__" in root:
                continue
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                files[os.path.relpath(path, folder).replace(os.sep, "/")] = f.read()
    return files


def test_a5_zip_matches_autograder_folder():
    with zipfile.ZipFile(A5_ZIP) as zf:
        zipped = {info.filename: zf.read(info) for info in zf.infolist() if not info.is_dir()}
    assert zipped == _folder_files(A5_SOURCE), "Rebuild A5.zip from autograder/ (see A5/README.md)"


def test_a5_scripts_are_executable_and_at_zip_root():
    with zipfile.ZipFile(A5_ZIP) as zf:
        for name in ("setup.sh", "run_autograder"):
            assert zf.getinfo(name).external_attr >> 16 & stat.S_IXUSR, f"{name} must be executable in A5.zip"


def _a5_modules():
    import importlib.util
    import sys

    sys.modules.pop("tests", None)
    spec = importlib.util.spec_from_file_location("tests", os.path.join(A5_SOURCE, "tests.py"))
    tests = importlib.util.module_from_spec(spec)
    sys.modules["tests"] = tests
    spec.loader.exec_module(tests)
    return tests


def _load_notebook_code(name):
    import json
    import types

    with open(os.path.join(A5_DIR, name)) as f:
        notebook = json.load(f)
    source = "\n".join(
        "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    )
    module = types.ModuleType("nb")
    exec(compile(source, name, "exec"), module.__dict__)
    return module


def _score(tests, module):
    score = 0
    for _name, points, check in tests.TESTS:
        try:
            check(module)
            score += points
        except Exception:  # AssertionError or the template's None
            pass
    return score


def test_a5_points_add_up_to_20():
    tests = _a5_modules()
    with open(os.path.join(A5_SOURCE, "grade_notebook.py")) as f:
        runs_points = float(re.search(r"^RUNS_POINTS = (\d+)$", f.read(), re.M).group(1))
    assert runs_points + sum(points for _, points, _ in tests.TESTS) == 20


def test_a5_solution_passes_and_template_fails_every_check():
    tests = _a5_modules()
    assert _score(tests, _load_notebook_code("stats.ipynb")) == 18
    assert _score(tests, _load_notebook_code("stats_TEMPLATE.ipynb")) == 0
