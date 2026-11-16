"""Grades the example assignments in real containers. Skipped when Docker is not running.

Builds each example's autograder with the same Dockerfile the app uses
(util/autograder_images.py) and grades through routes.submission.run_grading,
the single docker exec every upload goes through.
"""
import io
import json
import os
import shutil
import uuid
import zipfile

import pytest

docker = pytest.importorskip("docker")

from util.autograder_images import autograder_dockerfile  # noqa: E402

EXAMPLES = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assignment-examples"))


def _docker_client():
    try:
        client = docker.from_env()
        client.ping()
        return client
    except Exception:
        return None


CLIENT = _docker_client()
pytestmark = pytest.mark.skipif(CLIENT is None, reason="Docker is not running")


def _build(example, tmp_path_factory):
    build_dir = tmp_path_factory.mktemp(example)
    zip_name = f"{example}.zip"
    shutil.copy(os.path.join(EXAMPLES, example, zip_name), build_dir / zip_name)
    (build_dir / "Dockerfile").write_text(autograder_dockerfile(zip_name))
    tag = f"codeassist-example-it-{example.lower()}:{uuid.uuid4().hex[:8]}"
    CLIENT.images.build(path=str(build_dir), tag=tag, rm=True)
    return tag


@pytest.fixture(scope="module")
def container_for(tmp_path_factory):
    images, containers = {}, []

    def _get(example):
        if example not in images:
            images[example] = _build(example, tmp_path_factory)
        container = CLIENT.containers.run(
            image=images[example],
            name=f"example_it_{uuid.uuid4().hex[:8]}",
            detach=True,
            tty=True,
            command="tail -f /dev/null",
        )
        containers.append(container)
        return container

    yield _get
    for container in containers:
        container.remove(force=True)
    for tag in images.values():
        CLIENT.images.remove(tag, force=True)


def _grade(container, tmp_path, file_name, data):
    from routes import submission

    path = tmp_path / file_name
    path.write_bytes(data)
    proc = submission.run_grading(container, str(path), file_name, 120)
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")
    return json.loads(proc.stdout)


def _example_file(example, name):
    with open(os.path.join(EXAMPLES, example, name), "rb") as f:
        return f.read()


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_a1_python_still_grades_on_ubuntu_base(container_for, tmp_path):
    from util.results import results_score

    results = _grade(container_for("A1"), tmp_path, "calculator.py", _example_file("A1", "calculator.py"))
    assert results_score(results) > 0


def test_a4_java_reference_solution_scores_full(container_for, tmp_path):
    from util.results import results_score

    data = _zip({
        "Fraction.java": _example_file("A4", "Fraction.java"),
        "FractionCalculator.java": _example_file("A4", "FractionCalculator.java"),
    })
    results = _grade(container_for("A4"), tmp_path, "submission.zip", data)
    assert results_score(results) == 20


def test_a4_java_template_scores_zero_but_compiles(container_for, tmp_path):
    from util.results import results_score

    data = _zip({
        "src/Fraction.java": _example_file("A4", "Fraction_TEMPLATE.java"),
        "src/FractionCalculator.java": _example_file("A4", "FractionCalculator_TEMPLATE.java"),
    })
    results = _grade(container_for("A4"), tmp_path, "submission.zip", data)
    assert results_score(results) == 0
    assert all(t["name"] != "Compilation" for t in results["tests"])


def test_a4_java_compile_error_is_reported(container_for, tmp_path):
    data = _zip({
        "Fraction.java": b"public class Fraction { this does not compile }",
        "FractionCalculator.java": _example_file("A4", "FractionCalculator.java"),
    })
    results = _grade(container_for("A4"), tmp_path, "submission.zip", data)
    assert results["score"] == 0
    assert results["tests"][0]["name"] == "Compilation"
    assert "Fraction.java" in results["tests"][0]["output"]


def test_a4_java_missing_file_is_named(container_for, tmp_path):
    results = _grade(container_for("A4"), tmp_path, "Fraction.java", _example_file("A4", "Fraction.java"))
    assert results["score"] == 0
    assert "FractionCalculator.java" in results["tests"][0]["output"]
