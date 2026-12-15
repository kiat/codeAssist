"""Multi-file workspaces against real Docker. Skipped when Docker is not running.

Uses a small two-file Python autograder: the student's main.py imports
helpers/mathutil.py, and the tests import main.
"""
import io
import json
import uuid
import zipfile

import pytest

docker = pytest.importorskip("docker")

from api import create_app  # noqa: E402
from util.autograder_images import autograder_dockerfile  # noqa: E402
from util.workspace import stored_submission  # noqa: E402

RUN_AUTOGRADER = r"""#!/usr/bin/env bash
# Some autograders edit submitted files in place, so every grading path must
# leave them writable by the autograder user.
echo "# checked" >> /autograder/submission/helpers/mathutil.py || exit 1
cp -r /autograder/submission/. /autograder/source/student/
cd /autograder/source/student
python3 - <<'PY'
import json
tests = []
try:
    import main
    ok = main.add_twice(2, 3) == 10
    tests.append({"name": "add_twice", "score": 1 if ok else 0, "max_score": 1, "status": "passed" if ok else "failed"})
except Exception as exc:
    tests.append({"name": "import", "score": 0, "max_score": 1, "status": "failed", "output": repr(exc)})
json.dump({"tests": tests}, open("/autograder/results/results.json", "w"))
PY
"""

CORRECT = [
    {"path": "main.py", "content": "from helpers.mathutil import add\n\ndef add_twice(a, b):\n    return 2 * add(a, b)\n"},
    {"path": "helpers/__init__.py", "content": ""},
    {"path": "helpers/mathutil.py", "content": "def add(a, b):\n    return a + b\n"},
]
BUGGY = [dict(CORRECT[0]), CORRECT[1], {"path": "helpers/mathutil.py", "content": "def add(a, b):\n    return a - b\n"}]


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
def image(tmp_path_factory):
    build_dir = tmp_path_factory.mktemp("multifile")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        setup = zipfile.ZipInfo("setup.sh")
        setup.external_attr = 0o755 << 16
        zf.writestr(setup, "#!/usr/bin/env bash\nmkdir -p /autograder/source/student\n")
        run = zipfile.ZipInfo("run_autograder")
        run.external_attr = 0o755 << 16
        zf.writestr(run, RUN_AUTOGRADER)
    (build_dir / "multifile.zip").write_bytes(buf.getvalue())
    (build_dir / "Dockerfile").write_text(autograder_dockerfile("multifile.zip"))
    tag = f"codeassist-workspace-it:{uuid.uuid4().hex[:8]}"
    CLIENT.images.build(path=str(build_dir), tag=tag, rm=True)
    yield tag
    CLIENT.images.remove(tag, force=True)


def _grade_upload(image, tmp_path, files):
    """The upload/submit path: store the workspace, then grade it with run_grading."""
    from routes import submission

    file_name, data = stored_submission(files)
    path = tmp_path / file_name
    path.write_bytes(data)
    container = CLIENT.containers.run(
        image=image, name=f"ws_it_{uuid.uuid4().hex[:8]}", detach=True, tty=True, command="tail -f /dev/null"
    )
    try:
        proc = submission.run_grading(container, str(path), file_name, 60)
        assert proc.returncode == 0, proc.stderr.decode(errors="replace")
        return json.loads(proc.stdout)
    finally:
        container.remove(force=True)


def test_upload_of_several_files_grades_with_helper_import(app, image, tmp_path):
    from util.results import results_score

    assert results_score(_grade_upload(image, tmp_path, CORRECT)) == 1
    assert results_score(_grade_upload(image, tmp_path, BUGGY)) == 0


def test_editor_autograder_run_grades_workspace(app, image):
    from routes import code_editor
    from util.results import results_score

    results = code_editor._run_autograder_in_container(image, CORRECT, f"it-{uuid.uuid4().hex[:8]}", 60)
    assert results is not None
    assert results_score(results) == 1


def test_editor_run_imports_between_files(app):
    from routes import code_editor

    files = CORRECT + [{"path": "run_me.py", "content": "import main\nprint(main.add_twice(1, 1))\n"}]
    stdout, stderr, rc = code_editor._run_code_in_container(
        "python:3.11-slim", files, ["python", "run_me.py"], 30
    )
    assert rc == 0, stderr
    assert stdout.strip() == "4"
