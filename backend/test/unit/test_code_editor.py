"""Tests for the code_editor routes."""
import pytest
from api import create_app, db
from api.models import CodeDraft, Assignment, Course
from util.errors import BadRequestError


@pytest.fixture
def app():
    """Create a Flask app with the code_editor blueprint for testing."""
    app = create_app(config_class="config.TestConfig")
    with app.app_context():
        db.create_all()
        yield app
        db.drop_all()


@pytest.fixture
def client(app):
    """Flask test client for sending requests."""
    return app.test_client()


# ---------------------------------------------------------------------------
# save_code_draft
# ---------------------------------------------------------------------------

def test_save_code_draft_success(client, mocker):
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mock_commit = mocker.patch("routes.code_editor.db.session.commit")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    # No existing drafts — version should be 1
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hello')",
        "file_name": "solution.py",
        "auto_saved": False,
    })

    assert resp.status_code == 201
    data = resp.get_json()
    assert data["student_id"] == "stu-1"
    assert data["assignment_id"] == "asgn-1"
    assert data["content"] == "print('hello')"
    assert data["version_number"] == 1
    mock_add.assert_called_once()
    mock_commit.assert_called_once()


def test_save_code_draft_missing_fields(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        # missing assignment_id and content
    })
    assert resp.status_code == 400
    assert "Missing required fields" in resp.get_json()["message"]


def test_save_code_draft_content_too_long(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "x" * 100001,
    })
    assert resp.status_code == 400
    assert "maximum length" in resp.get_json()["message"].lower()


def test_save_code_draft_rejects_when_code_editor_disabled(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mock_assignment = mocker.Mock()
    mock_assignment.enable_code_editor = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 400
    assert "not enabled" in resp.get_json()["message"].lower()


def test_save_code_draft_increments_version(client, mocker):
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mock_commit = mocker.patch("routes.code_editor.db.session.commit")
    mock_query = mocker.patch("routes.code_editor.db.session.query")

    # Simulate existing draft at version 3
    existing_draft = mocker.Mock()
    existing_draft.version_number = 3
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = existing_draft

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('v4')",
    })

    assert resp.status_code == 201
    data = resp.get_json()
    assert data["version_number"] == 4


def test_save_code_draft_auto_saved_flag(client, mocker):
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mock_commit = mocker.patch("routes.code_editor.db.session.commit")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "x = 1",
        "auto_saved": True,
    })

    assert resp.status_code == 201
    data = resp.get_json()
    assert data["auto_saved"] is True


# ---------------------------------------------------------------------------
# get_code_drafts
# ---------------------------------------------------------------------------

def test_get_code_drafts_success(client, mocker):
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_schema = mocker.patch("routes.code_editor.CodeDraftSchema")

    fake_drafts = [{"id": "d1", "version_number": 1}]
    mock_query.return_value.filter_by.return_value.order_by.return_value.all.return_value = fake_drafts
    mock_schema.return_value.dump.return_value = fake_drafts

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.get("/get_code_drafts?student_id=stu-1&assignment_id=asgn-1")
    assert resp.status_code == 200
    assert resp.get_json() == fake_drafts


def test_get_code_drafts_missing_params(client):
    resp = client.get("/get_code_drafts")
    assert resp.status_code == 400
    assert "Missing" in resp.get_json()["message"]


def test_get_code_drafts_rejects_when_code_editor_disabled(client, mocker):
    mock_assignment = mocker.Mock()
    mock_assignment.enable_code_editor = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.get("/get_code_drafts?student_id=stu-1&assignment_id=asgn-1")
    assert resp.status_code == 400
    assert "not enabled" in resp.get_json()["message"].lower()


def test_get_code_drafts_empty(client, mocker):
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_schema = mocker.patch("routes.code_editor.CodeDraftSchema")
    mock_query.return_value.filter_by.return_value.order_by.return_value.all.return_value = []
    mock_schema.return_value.dump.return_value = []

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.get("/get_code_drafts?student_id=stu-1&assignment_id=asgn-1")
    assert resp.status_code == 200
    assert resp.get_json() == []


# ---------------------------------------------------------------------------
# get_latest_draft
# ---------------------------------------------------------------------------

def test_get_latest_draft_success(client, mocker):
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_schema = mocker.patch("routes.code_editor.CodeDraftSchema")

    fake_draft = {"id": "d3", "content": "print('latest')", "version_number": 3}
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = fake_draft
    mock_schema.return_value.dump.return_value = fake_draft

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.get("/get_latest_draft?student_id=stu-1&assignment_id=asgn-1")
    assert resp.status_code == 200
    assert resp.get_json()["content"] == "print('latest')"


def test_get_latest_draft_not_found(client, mocker):
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.get("/get_latest_draft?student_id=stu-1&assignment_id=asgn-1")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["message"] == "No drafts found"


def test_get_latest_draft_missing_params(client):
    resp = client.get("/get_latest_draft")
    assert resp.status_code == 400
    assert "Missing" in resp.get_json()["message"]


def test_get_latest_draft_rejects_when_code_editor_disabled(client, mocker):
    mock_assignment = mocker.Mock()
    mock_assignment.enable_code_editor = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.get("/get_latest_draft?student_id=stu-1&assignment_id=asgn-1")
    assert resp.status_code == 400
    assert "not enabled" in resp.get_json()["message"].lower()


# ---------------------------------------------------------------------------
# submit_code
# ---------------------------------------------------------------------------

def test_submit_code_missing_fields(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        # missing assignment_id and content
    })
    assert resp.status_code == 400
    assert "Missing required fields" in resp.get_json()["message"]


def test_submit_code_content_too_long(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "x" * 100001,
    })
    assert resp.status_code == 400
    assert "maximum length" in resp.get_json()["message"].lower()


def test_submit_code_assignment_not_found(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "notfound",
        "content": "print('hi')",
    })
    assert resp.status_code == 404
    assert "not found" in resp.get_json()["message"].lower()


def test_submit_code_assignment_not_published(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mock_assignment = mocker.Mock()
    mock_assignment.published = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    # First call: assignment lookup
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 400
    assert "not published" in resp.get_json()["message"].lower()


def test_submit_code_past_due_date(client, mocker):
    from datetime import datetime, timezone, timedelta

    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._verify_enrollment")

    mock_assignment = mocker.Mock()
    mock_assignment.enable_code_editor = True
    mock_assignment.published = True
    mock_assignment.enable_code_editor = True
    mock_assignment.late_submission = False
    mock_assignment.published_date = None
    mock_assignment.due_date = datetime.now(timezone.utc) - timedelta(days=1)
    mock_assignment.late_due_date = None
    mock_assignment.autograder_image_name = ""
    mock_assignment.autograder_timeout = 300

    mock_extension = mocker.Mock()
    mock_extension.release_date_extension = None
    mock_extension.due_date_extension = None
    mock_extension.late_due_date_extension = None

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        None,
    ]

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 400
    assert "past due date" in resp.get_json()["message"].lower()


def test_submit_code_rejects_when_code_editor_disabled(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mock_assignment = mocker.Mock()
    mock_assignment.enable_code_editor = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })

    assert resp.status_code == 400
    assert "not allowed" in resp.get_json()["message"].lower()


def test_submit_code_without_autograder_saves_submission_and_final_draft(client, mocker):
    from datetime import datetime, timezone, timedelta

    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._verify_enrollment")

    mock_assignment = mocker.Mock()
    mock_assignment.enable_code_editor = True
    mock_assignment.published = True
    mock_assignment.late_submission = False
    mock_assignment.published_date = datetime.now(timezone.utc) - timedelta(days=1)
    mock_assignment.due_date = datetime.now(timezone.utc) + timedelta(days=1)
    mock_assignment.late_due_date = None
    mock_assignment.autograder_image_name = ""

    assignment_query = mocker.Mock()
    assignment_query.filter_by.return_value.first.return_value = mock_assignment

    extension_query = mocker.Mock()
    extension_query.filter_by.return_value.first.return_value = None

    submission_count_query = mocker.Mock()
    submission_count_query.filter_by.return_value.count.return_value = 2

    old_submission_filter = mocker.Mock()
    old_submission_query = mocker.Mock()
    old_submission_query.filter_by.return_value = old_submission_filter

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.side_effect = [
        assignment_query,
        extension_query,
        submission_count_query,
        old_submission_query,
    ]
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mock_commit = mocker.patch("routes.code_editor.db.session.commit")
    mocker.patch("routes.code_editor.os.makedirs")
    mocker.patch("builtins.open", mocker.mock_open())
    mock_save_final_draft = mocker.patch("routes.code_editor._save_final_draft")
    lock = mocker.patch("routes.code_editor.lock_student_submissions")

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
        "file_name": "answer.py",
    })

    assert resp.status_code == 200
    assert resp.get_json()["message"] == "Code submitted. No autograder found."
    lock.assert_called_once_with("stu-1", "asgn-1")

    saved_submission = mock_add.call_args.args[0]
    assert saved_submission.file_name == "answer.py"
    assert saved_submission.student_id == "stu-1"
    assert saved_submission.assignment_id == "asgn-1"
    assert saved_submission.student_code_file == b"print('hi')"
    assert saved_submission.completed is True
    assert saved_submission.submission_number == 3
    old_submission_filter.update.assert_called_once_with({'active': False})
    mock_commit.assert_called_once()
    mock_save_final_draft.assert_called_once()
    assert mock_save_final_draft.call_args.args[2] == [{"path": "answer.py", "content": "print('hi')"}]


# ---------------------------------------------------------------------------
# run_code
# ---------------------------------------------------------------------------

def test_run_code_assignment_not_found(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "notfound",
        "content": "print('hi')",
    })
    assert resp.status_code == 404
    assert "not found" in resp.get_json()["message"].lower()


def test_run_code_not_published(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mock_assignment = mocker.Mock()
    mock_assignment.published = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 400
    assert "not published" in resp.get_json()["message"].lower()


def test_run_code_editor_not_enabled(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mock_assignment = mocker.Mock()
    mock_assignment.published = True
    mock_assignment.enable_code_editor = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 400
    assert "not allowed" in resp.get_json()["message"].lower()


def test_run_code_not_enrolled(client, mocker):
    from util.errors import ForbiddenError

    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mock_assignment = mocker.Mock()
    mock_assignment.published = True
    mock_assignment.enable_code_editor = True
    mock_assignment.course_id = "course-1"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    mocker.patch("routes.code_editor._verify_enrollment", side_effect=ForbiddenError("You are not enrolled in this course"))

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 403
    assert "not enrolled" in resp.get_json()["message"].lower()


def test_submit_code_editor_not_enabled(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mock_assignment = mocker.Mock()
    mock_assignment.published = True
    mock_assignment.enable_code_editor = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 400
    assert "not allowed" in resp.get_json()["message"].lower()


def test_submit_code_not_enrolled(client, mocker):
    from util.errors import ForbiddenError

    mocker.patch("routes.code_editor._verify_student")
    mock_assignment = mocker.Mock()
    mock_assignment.published = True
    mock_assignment.enable_code_editor = True
    mock_assignment.course_id = "course-1"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    mocker.patch("routes.code_editor._verify_enrollment", side_effect=ForbiddenError("You are not enrolled in this course"))

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
    })
    assert resp.status_code == 403
    assert "not enrolled" in resp.get_json()["message"].lower()


def test_rate_limit_evicts_idle_keys(client, mocker):
    from routes.code_editor import _run_code_timestamps, _run_code_rate_lock, _check_run_code_rate_limit, _RUN_CODE_RATE_WINDOW
    import time

    # Simulate entries that are outside the window
    old_time = time.time() - _RUN_CODE_RATE_WINDOW - 10
    with _run_code_rate_lock:
        _run_code_timestamps["stu-old"] = [old_time]

    # Call rate limiter — should prune old timestamp and record current request
    _check_run_code_rate_limit("stu-old")

    # Old timestamp evicted; new request recorded — entry has exactly 1 timestamp
    with _run_code_rate_lock:
        assert "stu-old" in _run_code_timestamps
        assert len(_run_code_timestamps["stu-old"]) == 1

    # Cleanup
    with _run_code_rate_lock:
        _run_code_timestamps.pop("stu-old", None)


# ---------------------------------------------------------------------------
# ai_chat
# ---------------------------------------------------------------------------

def test_ai_chat_missing_fields(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        # missing message
    })
    assert resp.status_code == 400
    assert "Missing" in resp.get_json()["message"]


def test_ai_chat_missing_assignment(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "message": "help me",
        # missing assignment_id
    })
    assert resp.status_code == 400
    assert "Missing" in resp.get_json()["message"]


def test_ai_chat_assignment_not_found(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "notfound",
        "message": "help me",
        "code": "print('hi')",
    })
    assert resp.status_code == 404
    assert "not found" in resp.get_json()["message"].lower()


def test_ai_chat_not_enabled(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = False

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })
    assert resp.status_code == 400
    assert "not enabled" in resp.get_json()["message"].lower()


def test_ai_chat_no_api_key(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )

    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = True
    mock_assignment.use_course_ai_default = True

    mock_course = mocker.Mock()
    mock_course.openai_api_key = ""
    mock_course.gemini_api_key = ""
    mock_course.claude_api_key = ""
    mock_course.ollama_base_url = ""
    mock_course.default_ai_provider = "openai"
    mock_course.default_ai_model = "gpt-4o-mini"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,  # assignment lookup
        mock_course,  # course lookup
    ]

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })
    assert resp.status_code == 400
    assert "not configured" in resp.get_json()["message"].lower()


def test_ai_chat_claude_not_found_returns_clean_model_error(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )
    mocker.patch("routes.code_editor.get_provider_credentials", return_value=("claude-key", None))
    mocker.patch("routes.code_editor.get_provider_and_model", return_value=("claude", "claude-3-5-sonnet-20241022"))
    mocker.patch("routes.code_editor.get_temperature", return_value=0.4)
    mocker.patch(
        "routes.code_editor._get_ai_chat_reply",
        side_effect=ValueError(
            'Claude API error: {"type":"error","error":{"type":"not_found_error",'
            '"message":"model: claude-3-5-sonnet-20241022"}}'
        ),
    )

    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = True
    mock_assignment.course_id = "course-1"
    mock_course = mocker.Mock()
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        mock_course,
    ]

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })

    assert resp.status_code == 400
    assert resp.get_json()["message"] == (
        "AI model 'claude-3-5-sonnet-20241022' is not available. "
        "Please contact your instructor."
    )


def test_ai_chat_uses_custom_openai_provider_with_assignment_key(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )
    mocker.patch("routes.code_editor.get_student_feedback_status", return_value={"remaining": 5, "wait_seconds": 0})
    mocker.patch("routes.code_editor.store_chat_message")
    mocker.patch("routes.code_editor.record_feedback_request")

    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = True
    mock_assignment.course_id = "course-1"
    mock_assignment.use_course_ai_default = False
    mock_assignment.ai_feedback_provider = "openai"
    mock_assignment.ai_feedback_model = "gpt-4o-mini"
    mock_assignment.ai_feedback_temperature = 0.3
    mock_assignment.ai_feedback_api_key = "encrypted-assignment-openai-key"

    mock_course = mocker.Mock()
    mock_course.openai_api_key = ""
    mock_course.gemini_api_key = ""
    mock_course.claude_api_key = ""
    mock_course.ollama_base_url = ""
    mock_course.default_ai_provider = "gemini"
    mock_course.default_ai_model = "gemini-1.5-flash"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        mock_course,
    ]
    mocker.patch(
        "ai_feedback.integration.decrypt_api_key",
        return_value="decrypted-openai-key",
    )

    fake_client = mocker.Mock()
    fake_client.chat.completions.create.return_value = mocker.Mock(
        choices=[
            mocker.Mock(
                message=mocker.Mock(
                    content="Start by checking the accumulator update.",
                )
            )
        ]
    )
    mock_openai = mocker.patch(
        "ai_feedback.integration.OpenAI",
        return_value=fake_client,
    )

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })

    assert resp.status_code == 200
    assert resp.get_json()["reply"] == "Start by checking the accumulator update."
    mock_openai.assert_called_once_with(api_key="decrypted-openai-key")
    fake_client.chat.completions.create.assert_called_once()
    assert fake_client.chat.completions.create.call_args.kwargs["model"] == "gpt-4o-mini"


def test_ai_chat_uses_custom_gemini_provider_without_openai_key(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )
    mocker.patch("routes.code_editor.get_student_feedback_status", return_value={"remaining": 5, "wait_seconds": 0})
    mocker.patch("routes.code_editor.store_chat_message")
    mocker.patch("routes.code_editor.record_feedback_request")

    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = True
    mock_assignment.course_id = "course-1"
    mock_assignment.use_course_ai_default = False
    mock_assignment.ai_feedback_provider = "gemini"
    mock_assignment.ai_feedback_model = "gemini-1.5-flash"
    mock_assignment.ai_feedback_temperature = 0.4
    mock_assignment.ai_feedback_api_key = ""

    mock_course = mocker.Mock()
    mock_course.openai_api_key = ""
    mock_course.gemini_api_key = "encrypted-gemini-key"
    mock_course.claude_api_key = ""
    mock_course.ollama_base_url = ""
    mock_course.default_ai_provider = "openai"
    mock_course.default_ai_model = "gpt-4o-mini"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        mock_course,
    ]
    mocker.patch(
        "ai_feedback.integration.decrypt_api_key",
        return_value="decrypted-gemini-key",
    )

    fake_response = mocker.Mock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": "Try checking the loop boundary first.",
                        }
                    ]
                }
            }
        ]
    }
    mock_post = mocker.patch("requests.post", return_value=fake_response)

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })

    assert resp.status_code == 200
    assert resp.get_json()["reply"] == "Try checking the loop boundary first."
    assert "gemini-1.5-flash:generateContent" in mock_post.call_args.args[0]
    assert mock_post.call_args.kwargs["params"]["key"] == "decrypted-gemini-key"


def test_ai_chat_retries_transient_gemini_unavailable(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )
    mocker.patch("routes.code_editor.get_student_feedback_status", return_value={"remaining": 5, "wait_seconds": 0})
    mocker.patch("routes.code_editor.store_chat_message")
    mocker.patch("routes.code_editor.record_feedback_request")

    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = True
    mock_assignment.course_id = "course-1"
    mock_assignment.use_course_ai_default = False
    mock_assignment.ai_feedback_provider = "gemini"
    mock_assignment.ai_feedback_model = "gemini-1.5-flash"
    mock_assignment.ai_feedback_temperature = 0.4
    mock_assignment.ai_feedback_api_key = ""

    mock_course = mocker.Mock()
    mock_course.openai_api_key = ""
    mock_course.gemini_api_key = "encrypted-gemini-key"
    mock_course.claude_api_key = ""
    mock_course.ollama_base_url = ""
    mock_course.default_ai_provider = "openai"
    mock_course.default_ai_model = "gpt-4o-mini"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        mock_course,
    ]
    mocker.patch(
        "ai_feedback.integration.decrypt_api_key",
        return_value="decrypted-gemini-key",
    )
    mocker.patch("ai_feedback.integration.time.sleep")

    unavailable_response = mocker.Mock()
    unavailable_response.status_code = 503
    unavailable_response.text = '{"error":{"status":"UNAVAILABLE"}}'

    success_response = mocker.Mock()
    success_response.status_code = 200
    success_response.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": "The temporary Gemini issue recovered.",
                        }
                    ]
                }
            }
        ]
    }
    mock_post = mocker.patch(
        "requests.post",
        side_effect=[unavailable_response, success_response],
    )

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })

    assert resp.status_code == 200
    assert resp.get_json()["reply"] == "The temporary Gemini issue recovered."
    assert mock_post.call_count == 2


def test_ai_chat_ollama_validates_base_url_before_request(mocker):
    from routes.code_editor import _get_ai_chat_reply

    mock_validate = mocker.patch(
        "routes.code_editor.validate_ollama_url",
        side_effect=BadRequestError("blocked host"),
    )
    mock_post = mocker.patch("routes.code_editor.requests.post")

    with pytest.raises(BadRequestError, match="blocked host"):
        _get_ai_chat_reply(
            "ollama",
            "http://169.254.169.254",
            None,
            "help me",
            "llama3",
            0.4,
        )

    mock_validate.assert_called_once_with("http://169.254.169.254")
    mock_post.assert_not_called()


def test_ai_chat_gemini_vertex_uses_server_managed_client(mocker):
    from routes.code_editor import _get_ai_chat_reply

    captured = {}
    fake_config = object()
    fake_client = object()

    class FakeGeminiProvider:
        def __init__(self, client):
            captured["client"] = client

        def generate(self, **kwargs):
            captured.update(kwargs)
            return "Check the recursive base case."

    mocker.patch("routes.code_editor.validate_model")
    mocker.patch("routes.code_editor.build_vertex_config", return_value=fake_config)
    mocker.patch("routes.code_editor.create_gemini_client", return_value=fake_client)
    mocker.patch("routes.code_editor.GeminiProvider", FakeGeminiProvider)

    reply = _get_ai_chat_reply(
        "gemini_vertex",
        None,
        None,
        "help me debug",
        "gemini-2.5-flash",
        0.4,
        vertex_location="us-central1",
    )

    assert reply == "Check the recursive base case."
    assert captured["client"] is fake_client
    assert captured["model"] == "gemini-2.5-flash"
    assert captured["temperature"] == 0.4
    assert captured["max_output_tokens"] == 700
    assert "help me debug" in captured["prompt"]


def test_ai_chat_course_not_found_reports_course_issue(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )
    mocker.patch("routes.code_editor.get_student_feedback_status", return_value={"remaining": 5, "wait_seconds": 0})
    mocker.patch("routes.code_editor.store_chat_message")
    mocker.patch("routes.code_editor.record_feedback_request")

    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = True
    mock_assignment.course_id = "missing-course"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        None,
    ]

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })

    assert resp.status_code == 400
    assert "Course not found" in resp.get_json()["message"]


def test_ai_chat_uses_custom_claude_provider_without_openai_key(client, mocker):
    mock_student = mocker.Mock()
    mock_student.coding_insights = "No history."
    mocker.patch("routes.code_editor._verify_student", return_value=mock_student)
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )
    mocker.patch("routes.code_editor.get_student_feedback_status", return_value={"remaining": 5, "wait_seconds": 0})
    mocker.patch("routes.code_editor.store_chat_message")
    mocker.patch("routes.code_editor.record_feedback_request")

    mock_assignment = mocker.Mock()
    mock_assignment.ai_feedback_enabled = True
    mock_assignment.course_id = "course-1"
    mock_assignment.use_course_ai_default = False
    mock_assignment.ai_feedback_provider = "claude"
    mock_assignment.ai_feedback_model = "claude-sonnet-5"
    mock_assignment.ai_feedback_temperature = 0.4
    mock_assignment.ai_feedback_api_key = ""

    mock_course = mocker.Mock()
    mock_course.openai_api_key = ""
    mock_course.gemini_api_key = ""
    mock_course.claude_api_key = "encrypted-claude-key"
    mock_course.ollama_base_url = ""
    mock_course.default_ai_provider = "openai"
    mock_course.default_ai_model = "gpt-4o-mini"

    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        mock_course,
    ]
    mocker.patch(
        "ai_feedback.integration.decrypt_api_key",
        return_value="decrypted-claude-key",
    )

    fake_response = mocker.Mock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "content": [
            {
                "type": "text",
                "text": "Look at the base case before changing the recursion.",
            }
        ]
    }
    mock_post = mocker.patch("requests.post", return_value=fake_response)

    resp = client.post("/ai_chat", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "message": "help me",
        "code": "print('hi')",
    })

    assert resp.status_code == 200
    assert resp.get_json()["reply"] == "Look at the base case before changing the recursion."
    assert mock_post.call_args.args[0] == "https://api.anthropic.com/v1/messages"
    assert mock_post.call_args.kwargs["headers"]["x-api-key"] == "decrypted-claude-key"
    assert (
        mock_post.call_args.kwargs["json"]["model"]
        == "claude-sonnet-5"
    )
    assert "temperature" not in mock_post.call_args.kwargs["json"]


# ---------------------------------------------------------------------------
# required submission file name
# ---------------------------------------------------------------------------

def _open_editor_assignment(mocker, submission_files=None):
    from datetime import datetime, timezone, timedelta

    assignment = mocker.Mock()
    assignment.enable_code_editor = True
    assignment.published = True
    assignment.late_submission = False
    assignment.published_date = datetime.now(timezone.utc) - timedelta(days=1)
    assignment.due_date = datetime.now(timezone.utc) + timedelta(days=1)
    assignment.late_due_date = None
    assignment.autograder_image_name = ""
    assignment.autograder_timeout = 30
    assignment.submission_files = submission_files
    return assignment


def test_submit_code_uses_required_file_name(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._verify_enrollment")
    assignment = _open_editor_assignment(mocker, ["calculator.py"])

    assignment_query = mocker.Mock()
    assignment_query.filter_by.return_value.first.return_value = assignment
    extension_query = mocker.Mock()
    extension_query.filter_by.return_value.first.return_value = None
    count_query = mocker.Mock()
    count_query.filter_by.return_value.count.return_value = 0
    mocker.patch("routes.code_editor.db.session.query", side_effect=[
        assignment_query, extension_query, count_query, mocker.Mock(),
    ])
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mocker.patch("routes.code_editor.db.session.commit")
    mocker.patch("routes.code_editor.os.makedirs")
    mock_open = mocker.patch("builtins.open", mocker.mock_open())
    mock_save_final_draft = mocker.patch("routes.code_editor._save_final_draft")

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
        "file_name": "a2.py",
    })

    assert resp.status_code == 200
    assert mock_add.call_args.args[0].file_name == "calculator.py"
    assert mock_open.call_args.args[0].endswith("calculator.py")
    assert mock_save_final_draft.call_args.args[2][0]["path"] == "calculator.py"


def test_save_code_draft_sanitizes_file_name(client, mocker):
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mocker.patch("routes.code_editor.db.session.commit")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = _open_editor_assignment(mocker)
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
        "file_name": "../../evil.py",
    })

    assert resp.status_code == 201
    assert mock_add.call_args.args[0].file_name == "evil.py"


def test_save_code_draft_uses_required_file_name(client, mocker):
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mocker.patch("routes.code_editor.db.session.commit")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = _open_editor_assignment(mocker, ["spiral.py"])
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "stu-1"

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
        "file_name": "renamed.py",
    })

    assert resp.status_code == 201
    assert mock_add.call_args.args[0].file_name == "spiral.py"


def test_run_code_uses_required_file_name(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mocker.patch("routes.code_editor._verify_enrollment")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    assignment = _open_editor_assignment(mocker, ["calculator.py"])
    mock_query.return_value.filter_by.return_value.first.side_effect = [assignment, None]
    run = mocker.patch("routes.code_editor._run_code_in_container", return_value=("ok\n", "", 0))

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('ok')",
        "file_name": "../x.py",
    })

    assert resp.status_code == 200
    assert run.call_args.args[2] == ["python", "calculator.py"]



def _open_run_assignment(mocker):
    from datetime import datetime, timezone, timedelta

    assignment = mocker.Mock()
    assignment.enable_code_editor = True
    assignment.published = True
    assignment.late_submission = False
    assignment.published_date = datetime.now(timezone.utc) - timedelta(days=1)
    assignment.due_date = datetime.now(timezone.utc) + timedelta(days=1)
    assignment.late_due_date = None
    assignment.autograder_image_name = "autograder-java"
    assignment.autograder_timeout = 30
    return assignment


def test_run_code_java_skips_python_and_uses_autograder_tests(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mocker.patch("routes.code_editor._verify_enrollment")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [_open_run_assignment(mocker), None]
    direct_run = mocker.patch("routes.code_editor._run_code_in_container")
    mocker.patch("routes.code_editor._run_autograder_in_container", return_value={
        "tests": [{"name": "a", "score": 1.0, "max_score": 1.0}, {"name": "b", "score": 1.0, "max_score": 1.0}],
    })

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "public class IntList {}",
        "file_name": "IntList.java",
    })

    assert resp.status_code == 200
    body = resp.get_json()
    direct_run.assert_not_called()
    assert body["score"] == 2.0
    assert body["passed"] is True
    assert len(body["tests"]) == 2
    assert "has no main method" in body["output"]


def test_run_code_python_still_runs_directly(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mocker.patch("routes.code_editor._verify_enrollment")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [_open_run_assignment(mocker), None]
    direct_run = mocker.patch("routes.code_editor._run_code_in_container", return_value=("hi\n", "", 0))
    mocker.patch("routes.code_editor._run_autograder_in_container", return_value={"score": 5, "tests": []})

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "content": "print('hi')",
        "file_name": "solution.py",
    })

    assert resp.status_code == 200
    direct_run.assert_called_once()
    assert resp.get_json()["output"].startswith("hi")
    assert resp.get_json()["score"] == 5


# ---------------------------------------------------------------------------
# Multi-file workspaces (files: [{path, content}])
# ---------------------------------------------------------------------------

def _draft_query(mocker, assignment):
    """db.session.query mock for save_code_draft: the assignment, then no earlier draft."""
    assignment_query = mocker.Mock()
    assignment_query.filter_by.return_value.first.return_value = assignment
    draft_query = mocker.Mock()
    draft_query.filter_by.return_value.order_by.return_value.first.return_value = None
    return mocker.patch("routes.code_editor.db.session.query", side_effect=[assignment_query, draft_query])


def test_save_code_draft_stores_whole_workspace(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    _draft_query(mocker, _open_editor_assignment(mocker, ["calculator.py"]))
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mocker.patch("routes.code_editor.db.session.commit")

    files = [
        {"path": "helpers/util.py", "content": "X = 1"},
        {"path": "calculator.py", "content": "from helpers.util import X"},
    ]
    resp = client.post("/save_code_draft", json={"student_id": "stu-1", "assignment_id": "asgn-1", "files": files})

    assert resp.status_code == 201
    draft = mock_add.call_args.args[0]
    assert draft.files == files
    # Each file is stored once: file_name names the main file, content stays empty.
    assert draft.file_name == "calculator.py"
    assert draft.content == ""
    assert resp.get_json()["files"] == files


def test_save_code_draft_rejects_path_traversal(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    _draft_query(mocker, _open_editor_assignment(mocker))
    mock_add = mocker.patch("routes.code_editor.db.session.add")

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "files": [{"path": "../../etc/passwd", "content": "x"}],
    })

    assert resp.status_code == 400
    mock_add.assert_not_called()


def test_save_code_draft_single_file_takes_required_name(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    _draft_query(mocker, _open_editor_assignment(mocker, ["calculator.py"]))
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mocker.patch("routes.code_editor.db.session.commit")

    resp = client.post("/save_code_draft", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "files": [{"path": "a2.py", "content": "x"}],
    })

    assert resp.status_code == 201
    draft = mock_add.call_args.args[0]
    # One top-level file uses the original columns only.
    assert (draft.file_name, draft.content, draft.files) == ("calculator.py", "x", None)
    assert resp.get_json()["files"] == [{"path": "calculator.py", "content": "x"}]


STUDENT_1 = "5f0c2b1e-8d3a-4c6b-9e7f-1a2b3c4d5e6f"
STUDENT_2 = "6a1d3c2f-9e4b-4d7c-8f0a-2b3c4d5e6f7a"
ASSIGNMENT = "7b2e4d3a-af5c-4e8d-9a1b-3c4d5e6f7a8b"


def _add_draft(version, auto_saved, student_id=STUDENT_1, assignment_id=ASSIGNMENT):
    from datetime import datetime, timezone
    import uuid

    db.session.add(CodeDraft(
        id=str(uuid.uuid4()), student_id=student_id, assignment_id=assignment_id,
        content=f"v{version}", file_name="a.py", version_number=version,
        saved_at=datetime.now(timezone.utc), auto_saved=auto_saved,
    ))


def test_auto_saves_keep_only_the_newest_and_every_manual_save(app):
    from routes.code_editor import KEEP_AUTO_SAVES, _create_draft

    for version in range(1, 15):
        _add_draft(version, auto_saved=version % 5 != 0)  # versions 5 and 10 are manual saves
    _add_draft(1, auto_saved=True, student_id=STUDENT_2)  # another student's draft is left alone
    db.session.commit()

    _create_draft(STUDENT_1, ASSIGNMENT, [{"path": "a.py", "content": "new"}], [], auto_saved=True)

    rows = db.session.query(CodeDraft).filter_by(student_id=STUDENT_1).all()
    auto = sorted(d.version_number for d in rows if d.auto_saved)
    manual = sorted(d.version_number for d in rows if not d.auto_saved)
    assert len(auto) == KEEP_AUTO_SAVES
    assert auto[-1] == 15
    assert manual == [5, 10]
    assert db.session.query(CodeDraft).filter_by(student_id=STUDENT_2).count() == 1


def test_manual_saves_are_never_pruned(app):
    from routes.code_editor import KEEP_AUTO_SAVES, _create_draft

    for version in range(1, KEEP_AUTO_SAVES + 5):
        _add_draft(version, auto_saved=False)
    db.session.commit()

    _create_draft(STUDENT_1, ASSIGNMENT, [{"path": "a.py", "content": "new"}], [], auto_saved=False)

    assert db.session.query(CodeDraft).filter_by(student_id=STUDENT_1).count() == KEEP_AUTO_SAVES + 5


def test_get_latest_draft_adds_files_for_old_drafts(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_schema = mocker.patch("routes.code_editor.CodeDraftSchema")
    mock_schema.return_value.dump.return_value = {"id": "d1", "content": "x = 1", "file_name": "a.py", "files": None}
    mock_query.return_value.filter_by.return_value.order_by.return_value.first.return_value = mocker.Mock()

    resp = client.get("/get_latest_draft?student_id=stu-1&assignment_id=asgn-1")

    assert resp.status_code == 200
    assert resp.get_json()["files"] == [{"path": "a.py", "content": "x = 1"}]


def _submit_queries(mocker, assignment):
    assignment_query = mocker.Mock()
    assignment_query.filter_by.return_value.first.return_value = assignment
    extension_query = mocker.Mock()
    extension_query.filter_by.return_value.first.return_value = None
    count_query = mocker.Mock()
    count_query.filter_by.return_value.count.return_value = 0
    mocker.patch("routes.code_editor.db.session.query", side_effect=[
        assignment_query, extension_query, count_query, mocker.Mock(),
    ])


def test_submit_code_several_files_stores_a_zip(client, mocker):
    import io
    import zipfile

    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._verify_enrollment")
    _submit_queries(mocker, _open_editor_assignment(mocker, ["Fraction.java", "FractionCalculator.java"]))
    mock_add = mocker.patch("routes.code_editor.db.session.add")
    mocker.patch("routes.code_editor.db.session.commit")
    mocker.patch("routes.code_editor.os.makedirs")
    mocker.patch("builtins.open", mocker.mock_open())
    mock_save_final_draft = mocker.patch("routes.code_editor._save_final_draft")

    files = [
        {"path": "Fraction.java", "content": "class Fraction {}"},
        {"path": "FractionCalculator.java", "content": "class FractionCalculator {}"},
    ]
    resp = client.post("/submit_code", json={"student_id": "stu-1", "assignment_id": "asgn-1", "files": files})

    assert resp.status_code == 200
    saved = mock_add.call_args.args[0]
    assert saved.file_name == "submission.zip"
    with zipfile.ZipFile(io.BytesIO(saved.student_code_file)) as zf:
        assert sorted(zf.namelist()) == ["Fraction.java", "FractionCalculator.java"]
    assert mock_save_final_draft.call_args.args[2] == files


def test_submit_code_rejects_missing_required_file(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._verify_enrollment")
    _submit_queries(mocker, _open_editor_assignment(mocker, ["Fraction.java", "FractionCalculator.java"]))
    mock_add = mocker.patch("routes.code_editor.db.session.add")

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "files": [{"path": "Fraction.java", "content": "class Fraction {}"}, {"path": "Main.java", "content": ""}],
    })

    assert resp.status_code == 400
    assert "FractionCalculator.java" in resp.get_json()["message"]
    mock_add.assert_not_called()


def test_submit_code_rejects_required_file_in_a_folder(client, mocker):
    """The autograder looks for required files at the top level."""
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._verify_enrollment")
    _submit_queries(mocker, _open_editor_assignment(mocker, ["calculator.py", "helpers.py"]))
    mock_add = mocker.patch("routes.code_editor.db.session.add")

    resp = client.post("/submit_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "files": [{"path": "src/calculator.py", "content": "x = 1"}, {"path": "helpers.py", "content": ""}],
    })

    assert resp.status_code == 400
    assert "calculator.py (found src/calculator.py)" in resp.get_json()["message"]
    mock_add.assert_not_called()


def _run_queries(mocker, assignment):
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [assignment, None]


def test_run_code_runs_the_entry_point_with_all_files(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mocker.patch("routes.code_editor._verify_enrollment")
    _run_queries(mocker, _open_editor_assignment(mocker))
    direct_run = mocker.patch("routes.code_editor._run_code_in_container", return_value=("3\n", "", 0))

    files = [{"path": "main.py", "content": "from helper import X; print(X)"}, {"path": "helper.py", "content": "X = 3"}]
    resp = client.post("/run_code", json={
        "student_id": "stu-1", "assignment_id": "asgn-1", "files": files, "entry_point": "main.py",
    })

    assert resp.status_code == 200
    image, sent_files, command, _timeout, _language = direct_run.call_args.args
    assert sent_files == files
    assert command == ["python", "main.py"]
    assert resp.get_json()["output"].startswith("3")


def test_run_code_unknown_entry_point_falls_back_to_main_file(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mocker.patch("routes.code_editor._verify_enrollment")
    _run_queries(mocker, _open_editor_assignment(mocker, ["calculator.py"]))
    direct_run = mocker.patch("routes.code_editor._run_code_in_container", return_value=("", "", 0))

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "files": [{"path": "helper.py", "content": ""}, {"path": "calculator.py", "content": ""}],
        "entry_point": "../nope.py",
    })

    assert resp.status_code == 200
    assert direct_run.call_args.args[2] == ["python", "calculator.py"]


def test_run_code_sends_workspace_to_autograder(client, mocker):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mocker.patch("routes.code_editor._verify_enrollment")
    assignment = _open_editor_assignment(mocker)
    assignment.autograder_image_name = "autograder-x"
    _run_queries(mocker, assignment)
    mocker.patch("routes.code_editor._run_code_in_container", return_value=("", "", 0))
    autograder = mocker.patch("routes.code_editor._run_autograder_in_container", return_value={"score": 4, "tests": []})

    files = [{"path": "a.py", "content": ""}, {"path": "b.py", "content": ""}]
    resp = client.post("/run_code", json={"student_id": "stu-1", "assignment_id": "asgn-1", "files": files})

    assert resp.status_code == 200
    assert autograder.call_args.args[1] == files
    assert resp.get_json()["score"] == 4


def test_ai_chat_sends_every_file_to_the_model(client, mocker):
    mocker.patch("routes.code_editor._verify_student", return_value=mocker.Mock(coding_insights=""))
    mocker.patch("routes.code_editor._verify_enrollment")
    mocker.patch(
        "routes.code_editor.check_feedback_limits",
        return_value={"allowed": True, "remaining": None, "wait_seconds": 0, "message": ""},
    )
    mocker.patch("routes.code_editor.get_chat_history", return_value=[])
    mocker.patch("routes.code_editor.get_recent_submission_history_text", return_value="")
    assignment = mocker.Mock(ai_feedback_enabled=True, course_id="course-1")
    mock_query = mocker.patch("routes.code_editor.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [assignment, mocker.Mock()]

    class Stop(Exception):
        pass

    context = mocker.patch("routes.code_editor.build_allowed_feedback_context", side_effect=Stop)

    with pytest.raises(Stop):
        client.post("/ai_chat", json={
            "student_id": "stu-1",
            "assignment_id": "asgn-1",
            "message": "why?",
            "files": [{"path": "main.py", "content": "import helper"}, {"path": "helper.py", "content": "X = 1"}],
        })

    code_text = context.call_args.kwargs["code_text"]
    assert "File: main.py\n```\nimport helper\n```" in code_text
    assert "File: helper.py\n```\nX = 1\n```" in code_text


# ---------------------------------------------------------------------------
# Assignment language: Java runs in the editor
# ---------------------------------------------------------------------------

JAVA_MAIN = "public class Main {\n    public static void main(String[] args) {\n        System.out.println(Helper.greet());\n    }\n}\n"
JAVA_HELPER = "public class Helper {\n    static String greet() { return \"hi\"; }\n}\n"


def _java_run(client, mocker, autograder_image=""):
    mocker.patch("routes.code_editor._verify_student")
    mocker.patch("routes.code_editor._check_run_code_rate_limit")
    mocker.patch("routes.code_editor._verify_enrollment")
    assignment = _open_editor_assignment(mocker)
    assignment.language = "java"
    assignment.autograder_image_name = autograder_image
    _run_queries(mocker, assignment)
    direct_run = mocker.patch("routes.code_editor._run_code_in_container", return_value=("hi\n", "", 0))
    autograder = mocker.patch("routes.code_editor._run_autograder_in_container", return_value={"tests": []})
    return direct_run, autograder


def test_run_code_java_without_autograder_uses_jdk_image(client, mocker):
    direct_run, _ = _java_run(client, mocker)
    files = [{"path": "Main.java", "content": JAVA_MAIN}, {"path": "Helper.java", "content": JAVA_HELPER}]

    resp = client.post("/run_code", json={
        "student_id": "stu-1", "assignment_id": "asgn-1", "files": files, "entry_point": "Main.java",
    })

    assert resp.status_code == 200
    image, sent_files, command, timeout, language = direct_run.call_args.args
    assert image == "eclipse-temurin:17-jdk"
    assert sent_files == files
    assert command[:2] == ["sh", "-c"] and command[2].endswith("java -cp /tmp/out Main")
    assert language == "java"
    assert timeout == 30 + 5
    assert resp.get_json()["output"].startswith("hi")


def test_run_code_java_with_autograder_runs_in_its_image_with_java_limits(client, mocker):
    direct_run, autograder = _java_run(client, mocker, autograder_image="autograder-a4")
    files = [{"path": "Main.java", "content": JAVA_MAIN}, {"path": "Helper.java", "content": JAVA_HELPER}]

    client.post("/run_code", json={"student_id": "stu-1", "assignment_id": "asgn-1", "files": files, "entry_point": "Main.java"})

    assert direct_run.call_args.args[0] == "autograder-a4"
    assert autograder.call_args.args[4] == "java"


def test_run_code_java_class_without_main_shows_tests_only(client, mocker):
    direct_run, _ = _java_run(client, mocker, autograder_image="autograder-a4")

    resp = client.post("/run_code", json={
        "student_id": "stu-1",
        "assignment_id": "asgn-1",
        "files": [{"path": "Helper.java", "content": JAVA_HELPER}],
        "entry_point": "Helper.java",
    })

    direct_run.assert_not_called()
    assert "Helper.java has no main method" in resp.get_json()["output"]
