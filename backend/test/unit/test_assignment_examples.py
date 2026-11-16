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
