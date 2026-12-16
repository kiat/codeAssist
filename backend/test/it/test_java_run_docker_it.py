"""The editor's Java Run and Java grading against real Docker. Skipped when Docker is not running."""
import os
import shutil
import uuid

import pytest

docker = pytest.importorskip("docker")

from api import create_app  # noqa: E402
from util.autograder_images import autograder_dockerfile  # noqa: E402
from util.languages import DEFAULT_RUN_IMAGES, run_command  # noqa: E402

EXAMPLES = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assignment-examples"))

MAIN = """package app;

import util.Helper;

public class Main {
    public static void main(String[] args) {
        System.out.println(Helper.greet("Java"));
    }
}
"""
HELPER = """package util;

public class Helper {
    public static String greet(String name) {
        return "Hello, " + name + "!";
    }
}
"""
WORKSPACE = [
    {"path": "src/app/Main.java", "content": MAIN},
    {"path": "src/util/Helper.java", "content": HELPER},
]


def _docker_client():
    try:
        client = docker.from_env()
        client.ping()
        return client
    except Exception:
        return None


CLIENT = _docker_client()
pytestmark = pytest.mark.skipif(CLIENT is None, reason="Docker is not running")


@pytest.fixture
def app():
    app = create_app("config.TestConfig")
    with app.app_context():
        yield app


@pytest.fixture(scope="module")
def a4_image(tmp_path_factory):
    build_dir = tmp_path_factory.mktemp("a4")
    shutil.copy(os.path.join(EXAMPLES, "A4", "A4.zip"), build_dir / "A4.zip")
    (build_dir / "Dockerfile").write_text(autograder_dockerfile("A4.zip"))
    tag = f"codeassist-java-it:{uuid.uuid4().hex[:8]}"
    CLIENT.images.build(path=str(build_dir), tag=tag, rm=True)
    yield tag
    CLIENT.images.remove(tag, force=True)


def _run(image, files, entry):
    from routes import code_editor

    source = next(f["content"] for f in files if f["path"] == entry)
    return code_editor._run_code_in_container(image, files, run_command(entry, source), 90, "java")


def test_java_run_without_autograder_uses_the_jdk_image(app):
    stdout, stderr, rc = _run(DEFAULT_RUN_IMAGES["java"], WORKSPACE, "src/app/Main.java")
    assert rc == 0, stderr
    assert stdout.strip() == "Hello, Java!"


def test_java_run_in_the_autograder_image_as_nobody(app, a4_image):
    stdout, stderr, rc = _run(a4_image, WORKSPACE, "src/app/Main.java")
    assert rc == 0, stderr
    assert stdout.strip() == "Hello, Java!"


def test_java_compile_error_is_shown(app, a4_image):
    broken = [WORKSPACE[0], {"path": "src/util/Helper.java", "content": "package util; public class Helper { oops }"}]
    stdout, stderr, rc = _run(a4_image, broken, "src/app/Main.java")
    assert rc != 0
    assert "Helper.java" in stderr and "error" in stderr


def test_a4_grades_from_the_editor_with_java_limits(app, a4_image):
    from routes import code_editor
    from util.results import results_score

    files = []
    for name in ("Fraction.java", "FractionCalculator.java"):
        with open(os.path.join(EXAMPLES, "A4", name)) as f:
            files.append({"path": name, "content": f.read()})

    results = code_editor._run_autograder_in_container(a4_image, files, f"it-{uuid.uuid4().hex[:8]}", 120, "java")

    assert results is not None
    assert results_score(results) == 20
