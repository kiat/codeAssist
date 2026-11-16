import docker
import uuid
from datetime import datetime, timezone

import pytest
from api import create_app, db
from api.models import Assignment, Submission, AssignmentExtension, Course, Enrollment, User
from api.schemas import AssignmentSchema


@pytest.fixture
def app():
    """Create a Flask app with the assignment blueprint for testing."""
    app = create_app(config_class="config.TestConfig")
    with app.app_context():
        yield app


@pytest.fixture
def client(app):
    """Flask test client for sending requests."""
    return app.test_client()


def _mock_course_role(mocker, role="instructor"):
    return mocker.patch("util.auth.get_user_course_role", return_value=role)


def mock_ai_feedback_route_queries(mocker, assignment):
    course = Course(id=assignment.course_id, instructor_id="instructor-uuid")

    assignment_query = mocker.Mock()
    assignment_query.filter_by.return_value.first.return_value = assignment

    course_query = mocker.Mock()
    course_query.filter_by.return_value.first.return_value = course

    enrollment_query = mocker.Mock()
    enrollment_query.filter_by.return_value.first.return_value = Enrollment(
        student_id="instructor-uuid", course_id=assignment.course_id, role="instructor"
    )

    def query_side_effect(model):
        if model is Assignment:
            return assignment_query
        if model is Course:
            return course_query
        if model is Enrollment:
            return enrollment_query
        raise AssertionError(f"Unexpected model queried: {model}")

    mock_query = mocker.patch("routes.ai_feedback.db.session.query")
    mock_query.side_effect = query_side_effect
    return mock_query



def test_update_assignment_success(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.update.return_value = 1
    mock_commit = mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid",
        "name": "Updated",
        "course_id": "course-uuid"
    })

    assert resp.status_code == 200
    assert resp.json["message"] == "Assignment updated successfully"
    mock_commit.assert_called_once()


def test_update_assignment_saves_description(client, mocker, login_as):
    mock_assignment = Assignment(
        id="some-uuid",
        name="Old",
        course_id="course-uuid",
        description="Old description",
    )
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid",
        "name": "Updated",
        "course_id": "course-uuid",
        "description": "  Implement BFS over an unweighted graph.  ",
    })

    assert resp.status_code == 200
    assert mock_assignment.description == "Implement BFS over an unweighted graph."


def test_update_assignment_cannot_change_hold_grades(client, mocker, login_as):
    """hold_grades is locked at creation; grades_published(_at) only via /publish_grades."""
    mock_assignment = Assignment(
        id="some-uuid",
        name="Old",
        course_id="course-uuid",
        hold_grades=False,
        grades_published=False,
        grades_published_at=None,
    )
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid",
        "name": "Updated",
        "course_id": "course-uuid",
        "hold_grades": True,
        "grades_published": True,
        "grades_published_at": "2026-01-01T00:00:00+00:00",
    })

    assert resp.status_code == 200
    assert mock_assignment.hold_grades is False
    assert mock_assignment.grades_published is False
    assert mock_assignment.grades_published_at is None


def test_update_assignment_cannot_change_container_fields(client, mocker, login_as):
    mock_assignment = Assignment(
        id="some-uuid",
        name="Old",
        course_id="course-uuid",
        container_id="real-container-id",
        autograder_image_name="autograder-some-uuid",
    )
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid",
        "name": "Updated",
        "course_id": "course-uuid",
        "container_id": "postgres_container",
        "autograder_image_name": "postgres:15.3",
    })

    assert resp.status_code == 200
    assert mock_assignment.name == "Updated"
    assert mock_assignment.container_id == "real-container-id"
    assert mock_assignment.autograder_image_name == "autograder-some-uuid"


def test_update_assignment_duplicate_name(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = mocker.Mock()
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid",
        "name": "Duplicate",
        "course_id": "course-uuid"
    })

    assert resp.status_code == 400
    assert "already exists" in resp.json["message"]


def test_update_assignment_not_found(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.first.return_value = None
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "notfound-uuid",
        "name": "Anything",
        "course_id": "course-uuid"
    })

    assert resp.status_code == 404
    assert resp.json["message"] == "Assignment not found"



def test_get_assignment_success(client, mocker, login_as):
    """Happy-path lookup by an enrolled user."""
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_assignment = Assignment(id="assignment-uuid", name="Test Assignment", course_id="course-uuid")

    # chain: session.query(...).filter_by(...).first() -> mock_assignment
    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment
    role = _mock_course_role(mocker, "student")
    login_as("student-uuid")

    resp = client.get("/get_assignment?assignment_id=assignment-uuid")

    assert resp.status_code == 200
    assert resp.json["id"] == "assignment-uuid"
    assert resp.json["name"] == "Test Assignment"
    mock_query.return_value.filter_by.assert_called_once_with(id="assignment-uuid")
    role.assert_called_once_with("student-uuid", "course-uuid")


def test_get_assignment_unauthenticated(client, mocker):
    mock_query = mocker.patch("routes.assignment.db.session.query")

    resp = client.get("/get_assignment?assignment_id=assignment-uuid")

    assert resp.status_code == 401
    mock_query.assert_not_called()


def test_get_assignment_forbidden_when_not_enrolled(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = Assignment(
        id="assignment-uuid", name="Test Assignment", course_id="course-uuid"
    )
    _mock_course_role(mocker, None)
    login_as("outsider-uuid")

    resp = client.get("/get_assignment?assignment_id=assignment-uuid")

    assert resp.status_code == 403


def test_assignment_description_schema_round_trip(app):
    with app.app_context():
        db.create_all()
        assignment_id = str(uuid.uuid4())
        course_id = str(uuid.uuid4())
        assignment = Assignment(
            id=assignment_id,
            name="BFS Lab",
            course_id=course_id,
            description="Use BFS to find shortest paths in an unweighted graph.",
        )
        db.session.add(assignment)
        db.session.commit()

        loaded = db.session.get(Assignment, assignment_id)
        serialized = AssignmentSchema().dump(loaded)

        assert loaded.description == "Use BFS to find shortest paths in an unweighted graph."
        assert serialized["description"] == loaded.description
        db.drop_all()


def test_get_assignment_does_not_return_assignment_api_key(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_assignment = Assignment(
        id="assignment-uuid",
        name="AI Assignment",
        course_id="course-uuid",
        ai_feedback_api_key="encrypted-assignment-key",
    )

    mock_query.return_value.filter_by.return_value.first.return_value = mock_assignment
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.get("/get_assignment?assignment_id=assignment-uuid")

    assert resp.status_code == 200
    assert resp.json["has_assignment_ai_key"] is True
    assert "ai_feedback_api_key" not in resp.json


def test_get_assignment_empty(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None
    login_as("student-uuid")

    resp = client.get("/get_assignment?assignment_id=empty-uuid")
    assert resp.status_code == 404
    assert resp.json["message"] == "Assignment not found"


def test_get_assignment_ai_settings_returns_normalized_defaults(client, mocker):
    mock_assignment = Assignment(
        id="assignment-uuid",
        name="AI Assignment",
        course_id="course-uuid",
        ai_feedback_enabled=True,
        use_course_ai_default=True,
    )
    mock_ai_feedback_route_queries(mocker, mock_assignment)

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.get("/assignments/assignment-uuid/ai-settings")

    assert resp.status_code == 200
    assert resp.json["ai_feedback_enabled"] is True
    assert resp.json["ai_feedback_prompts"][0]["id"] == "check_correctness"
    assert resp.json["ai_allowed_inputs"]["student_code"] is True
    assert resp.json["ai_allowed_inputs"]["test_cases"] is False
    assert "feedback_prompts" not in resp.json
    assert "allowed_inputs" not in resp.json
    assert resp.json["ai_feedback_max_requests"] is None
    assert resp.json["ai_feedback_wait_seconds"] == 0


def test_update_assignment_ai_settings_saves_prompts_and_allowed_inputs(client, mocker):
    mock_assignment = Assignment(
        id="assignment-uuid",
        name="AI Assignment",
        course_id="course-uuid",
        ai_feedback_enabled=True,
    )
    mock_ai_feedback_route_queries(mocker, mock_assignment)
    mock_commit = mocker.patch("routes.ai_feedback.db.session.commit")

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.put(
        "/assignments/assignment-uuid/ai-settings",
        json={
            "feedback_prompts": [
                {
                    "id": "debug_failed_tests",
                    "title": "Debug Failed Tests",
                    "prompt": "Explain failed tests without solving.",
                    "enabled": True,
                }
            ],
            "allowed_inputs": {
                "assignment_description": True,
                "student_code": False,
                "test_results": True,
                "test_cases": False,
                "student_output": False,
            },
            "ai_feedback_max_requests": 3,
            "ai_feedback_wait_seconds": 60,
        },
    )

    assert resp.status_code == 200
    assert mock_assignment.ai_feedback_prompts[0]["id"] == "debug_failed_tests"
    assert mock_assignment.ai_feedback_prompt == "Explain failed tests without solving."
    assert mock_assignment.ai_allowed_inputs["student_code"] is False
    assert mock_assignment.ai_allowed_inputs["student_output"] is False
    assert mock_assignment.ai_feedback_max_requests == 3
    assert mock_assignment.ai_feedback_wait_seconds == 60
    mock_commit.assert_called_once()


def test_update_assignment_ai_settings_rejects_invalid_prompt(client, mocker):
    mock_assignment = Assignment(
        id="assignment-uuid",
        name="AI Assignment",
        course_id="course-uuid",
    )
    mock_ai_feedback_route_queries(mocker, mock_assignment)
    mock_rollback = mocker.patch("routes.ai_feedback.db.session.rollback")

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.put(
        "/assignments/assignment-uuid/ai-settings",
        json={
            "feedback_prompts": [
                {
                    "id": "invalid",
                    "title": "",
                    "prompt": "Explain failed tests.",
                    "enabled": True,
                }
            ]
        },
    )

    assert resp.status_code == 400
    assert "Prompt title is required" in resp.json["message"]
    mock_rollback.assert_called_once()


# ---------------------------------------------------------------------------
# create_assignment
# ---------------------------------------------------------------------------

def test_create_assignment_success(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = None
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mock_commit = mocker.patch("routes.assignment.db.session.commit")

    new_assignment = Assignment(id="123", name="New Assignment", course_id="course-uuid")
    mock_query.return_value.filter_by.return_value.first.return_value = new_assignment
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/create_assignment", json={
        "name": "New Assignment",
        "course_id": "course-uuid"
    })

    assert resp.status_code == 200
    # --- relaxed: only verify the key fields we expect, ignore extras ---
    assert resp.json["id"] == "123"
    assert resp.json["name"] == "New Assignment"
    assert resp.json["course_id"] == "course-uuid"

    mock_add.assert_called_once()
    mock_commit.assert_called_once()


def test_create_assignment_saves_description(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = None
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    created_assignment = Assignment(
        id="123",
        name="New Assignment",
        course_id="course-uuid",
        description="Explain recursion base cases.",
    )
    mock_query.return_value.filter_by.return_value.first.return_value = created_assignment

    resp = client.post("/create_assignment", json={
        "name": "New Assignment",
        "course_id": "course-uuid",
        "description": "  Explain recursion base cases.  ",
    })

    assert resp.status_code == 200
    saved_assignment = mock_add.call_args.args[0]
    assert saved_assignment.description == "Explain recursion base cases."
    assert resp.json["description"] == "Explain recursion base cases."


def test_create_assignment_saves_hold_grades(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = None
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    created_assignment = Assignment(
        id="123",
        name="New Assignment",
        course_id="course-uuid",
        hold_grades=True,
    )
    mock_query.return_value.filter_by.return_value.first.return_value = created_assignment

    resp = client.post("/create_assignment", json={
        "name": "New Assignment",
        "course_id": "course-uuid",
        "hold_grades": True,
    })

    assert resp.status_code == 200
    saved_assignment = mock_add.call_args.args[0]
    assert saved_assignment.hold_grades is True


def test_create_assignment_rejects_too_long_description(client, mocker):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = None

    resp = client.post("/create_assignment", json={
        "name": "New Assignment",
        "course_id": "course-uuid",
        "description": "x" * 20001,
    })

    assert resp.status_code == 400
    assert "description is too long" in resp.json["message"]



def test_create_assignment_duplicate(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = mocker.Mock()
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/create_assignment", json={
        "name": "Duplicate",
        "course_id": "course-uuid"
    })

    assert resp.status_code == 400
    assert "already exists" in resp.json["message"]



def test_duplicate_assignment_success(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    old_assignment = Assignment(id="old-id", name="Old")
    mock_query.return_value.filter_by.return_value.one_or_none.side_effect = [
        old_assignment,  # first lookup – old assignment
        None             # second lookup – ensure new name is free
    ]
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mock_commit = mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/duplicate_assignment", json={
        "oldAssignmentId": "old-id",
        "newAssignmentTitle": "New Title",
        "currentCourseId": "course-uuid"
    })

    assert resp.status_code == 200
    assert resp.json["name"] == "New Title"
    mock_add.assert_called_once()
    mock_commit.assert_called_once()


def test_duplicate_assignment_does_not_share_container(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    old_assignment = Assignment(
        id="old-id",
        name="Old",
        container_id="live-container-id",
        autograder_image_name="autograder-old-id",
    )
    mock_query.return_value.filter_by.return_value.one_or_none.side_effect = [
        old_assignment,
        None,
    ]
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/duplicate_assignment", json={
        "oldAssignmentId": "old-id",
        "newAssignmentTitle": "New Title",
        "currentCourseId": "course-uuid"
    })

    assert resp.status_code == 200
    new_assignment = mock_add.call_args.args[0]
    assert new_assignment.id != "old-id"
    assert new_assignment.container_id is None
    assert new_assignment.autograder_image_name == "autograder-old-id"
    assert old_assignment.container_id == "live-container-id"


def test_duplicate_assignment_resets_grades_published(client, mocker, login_as):
    """hold_grades carries over as a setting; grades_published(_at) must reset
    since the duplicate has no submissions of its own yet."""
    mock_query = mocker.patch("routes.assignment.db.session.query")
    old_assignment = Assignment(
        id="old-id",
        name="Old",
        hold_grades=True,
        grades_published=True,
        grades_published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    mock_query.return_value.filter_by.return_value.one_or_none.side_effect = [
        old_assignment,
        None,
    ]
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/duplicate_assignment", json={
        "oldAssignmentId": "old-id",
        "newAssignmentTitle": "New Title",
        "currentCourseId": "course-uuid"
    })

    assert resp.status_code == 200
    new_assignment = mock_add.call_args.args[0]
    assert new_assignment.hold_grades is True
    assert new_assignment.grades_published is False
    assert new_assignment.grades_published_at is None


def test_duplicate_assignment_old_not_found(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.side_effect = [None, None]
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/duplicate_assignment", json={
        "oldAssignmentId": "notfound-id",
        "newAssignmentTitle": "New",
        "currentCourseId": "course-uuid"
    })

    assert resp.status_code == 404
    assert "Old assignment not found" in resp.json["message"]


def test_duplicate_assignment_name_conflict(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    old_assignment = Assignment(id="old-id", name="Old")
    mock_query.return_value.filter_by.return_value.one_or_none.side_effect = [
        old_assignment,    # old assignment exists
        mocker.Mock()      # new name already in use
    ]
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/duplicate_assignment", json={
        "oldAssignmentId": "old-id",
        "newAssignmentTitle": "Conflict",
        "currentCourseId": "course-uuid"
    })

    assert resp.status_code == 404
    assert "already exists in this course" in resp.json["message"]



def test_delete_assignment_not_found(client, mocker):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.delete("/delete_assignment?assignment_id=notfound-id")
    assert resp.status_code == 404
    assert "Assignment not found" in resp.json["message"]


def test_delete_assignment_with_submissions(client, mocker):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_delete = mocker.patch("routes.assignment.db.session.delete")
    mock_commit = mocker.patch("routes.assignment.db.session.commit")

    mock_assignment = Assignment(id="assign-id", course_id="course-uuid")
    mock_enrollment = mocker.Mock()
    mock_enrollment.role = "instructor"
    mock_submission = Submission(id="sub-id", assignment_id="assign-id")

    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,   # assignment auth lookup
        mock_enrollment,   # enrollment auth lookup
    ]
    mock_query.return_value.filter.return_value.all.return_value = [mock_submission]
    mock_query.return_value.filter_by.return_value.delete.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.delete("/delete_assignment?assignment_id=assign-id")
    assert resp.status_code == 200
    assert "Assignment deleted successfully" in resp.json["message"]
    assert mock_delete.call_count >= 1
    mock_commit.assert_called()


def test_delete_submissions(client, mocker):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_commit = mocker.patch("routes.assignment.db.session.commit")
    mock_delete = mocker.patch("routes.assignment.db.session.delete")

    mock_assignment = Assignment(id="assign-id", course_id="course-uuid")
    mock_enrollment = mocker.Mock()
    mock_enrollment.role = "instructor"

    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,  # assignment_for_auth lookup
        mock_enrollment,  # enrollment auth lookup
    ]
    mock_query.return_value.filter_by.return_value.all.return_value = [
        Submission(id="sub-1"), Submission(id="sub-2")
    ]

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.delete("/delete_submissions?assignment_id=assign-id")
    assert resp.status_code == 200
    assert "Submissions deleted successfully" in resp.json
    assert mock_delete.call_count == 2
    mock_commit.assert_called()


# ---------------------------------------------------------------------------
# assignment extensions
# ---------------------------------------------------------------------------

def test_create_extension_success(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        Assignment(id="assign-id", course_id="course-uuid"),  # auth lookup
        None,  # no existing extension
        AssignmentExtension(id="new-ext-id"),  # created extension re-fetch
    ]
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mock_commit = mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/create_extension", json={
        "assignment_id": "assign-id",
        "student_id": "student-id",
        "release_date_extension": "2025-10-01T10:00:00Z",
        "due_date_extension": "2025-10-05T23:59:59Z",
        "late_due_date_extension": "2025-10-10T23:59:59Z"
    })

    assert resp.status_code == 200
    mock_add.assert_called_once()
    mock_commit.assert_called()


def test_create_extension_existing(client, mocker, login_as):
    with client.application.app_context():
        mock_query = mocker.patch("routes.assignment.db.session.query")
        mock_query.return_value.filter_by.return_value.first.side_effect = [
            Assignment(id="assign-id", course_id="course-uuid"),  # auth lookup
            AssignmentExtension(id="old-ext-id"),
            AssignmentExtension(id="new-ext-id"),  # created extension re-fetch
        ]

        mock_delete = mocker.patch("routes.assignment.db.session.delete")
        mock_commit = mocker.patch("routes.assignment.db.session.commit")
        _mock_course_role(mocker)
        login_as("instructor-uuid")

        resp = client.post("/create_extension", json={
            "assignment_id": "assign-id",
            "student_id": "student-id",
            "release_date_extension": "2025-10-01T10:00:00Z",
            "due_date_extension": "2025-10-05T23:59:59Z",
            "late_due_date_extension": "2025-10-10T23:59:59Z"
        })

        assert resp.status_code == 200
        mock_delete.assert_called_once()
        mock_commit.assert_called()


def test_get_extension(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_ext = AssignmentExtension(id="ext-id", assignment_id="assign-id", student_id="student-id")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_ext
    login_as("student-id")

    resp = client.get("/get_extension?assignment_id=assign-id&student_id=student-id")
    assert resp.status_code == 200
    assert resp.json["id"] == "ext-id"


def test_get_extension_unauthenticated(client):
    resp = client.get("/get_extension?assignment_id=assign-id&student_id=student-id")
    assert resp.status_code == 401


def test_get_extension_other_student_forbidden(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = Assignment(
        id="assign-id", name="A1", course_id="course-uuid"
    )
    _mock_course_role(mocker, "student")
    login_as("other-student")

    resp = client.get("/get_extension?assignment_id=assign-id&student_id=student-id")
    assert resp.status_code == 403


def test_get_extension_staff_can_read_any_student(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        Assignment(id="assign-id", name="A1", course_id="course-uuid"),
        AssignmentExtension(id="ext-id", assignment_id="assign-id", student_id="student-id"),
    ]
    _mock_course_role(mocker, "ta")
    login_as("ta-uuid")

    resp = client.get("/get_extension?assignment_id=assign-id&student_id=student-id")
    assert resp.status_code == 200
    assert resp.json["id"] == "ext-id"


def test_get_assignment_extensions(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    assignment_lookup = mocker.Mock()
    assignment_lookup.filter_by.return_value.first.return_value = Assignment(
        id="assign-id", name="A1", course_id="course-uuid"
    )
    extensions_lookup = mocker.Mock()
    extensions_lookup.filter_by.return_value = [
        AssignmentExtension(id="ext-1"),
        AssignmentExtension(id="ext-2")
    ]
    mock_query.side_effect = [assignment_lookup, extensions_lookup]
    _mock_course_role(mocker, "ta")
    login_as("ta-uuid")

    resp = client.get("/get_assignment_extensions?assignment_id=assign-id")
    assert resp.status_code == 200
    assert len(resp.json) == 2


def test_get_assignment_extensions_forbidden_for_student(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = Assignment(
        id="assign-id", name="A1", course_id="course-uuid"
    )
    _mock_course_role(mocker, "student")
    login_as("student-uuid")

    resp = client.get("/get_assignment_extensions?assignment_id=assign-id")
    assert resp.status_code == 403


def test_get_assignment_extensions_unauthenticated(client):
    resp = client.get("/get_assignment_extensions?assignment_id=assign-id")
    assert resp.status_code == 401


def test_delete_extension_found(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_ext = AssignmentExtension(id="ext-id", assignment_id="assign-id")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_ext,
        Assignment(id="assign-id", course_id="course-uuid"),  # auth lookup
    ]
    mock_query.return_value.filter_by.return_value.all.return_value = []
    mock_delete = mocker.patch("routes.assignment.db.session.delete")
    mock_commit = mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.delete("/delete_extension?extension_id=ext-id")
    assert resp.status_code == 200
    assert resp.json["message"] == "Extension deleted successfully"
    mock_delete.assert_called_with(mock_ext)
    mock_commit.assert_called()


def test_delete_extension_not_found(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.all.return_value = []
    login_as("instructor-uuid")

    resp = client.delete("/delete_extension?extension_id=notfound-id")
    assert resp.status_code == 404
    assert "Extension not found" in resp.json["message"]



ADMIN_ID = "00000000-0000-0000-0000-0000000000a1"
INSTR_ID = "00000000-0000-0000-0000-0000000000b1"
OTHER_ID = "00000000-0000-0000-0000-0000000000b2"
COURSE_1 = "00000000-0000-0000-0000-0000000000c1"
COURSE_2 = "00000000-0000-0000-0000-0000000000c2"
COURSE_3 = "00000000-0000-0000-0000-0000000000c3"


@pytest.fixture
def courses_for_listing(app):
    db.create_all()
    db.session.add_all([
        User(id=ADMIN_ID, name="Admin", email_address="a@x.edu", password="x", sis_user_id="a1", role="admin"),
        User(id=INSTR_ID, name="Instr", email_address="i@x.edu", password="x", sis_user_id="i1", role="instructor"),
        Course(id=COURSE_1, name="Course 1", instructor_id=INSTR_ID, entryCode="C1", semester="Fall", year="2026"),
        Course(id=COURSE_2, name="Course 2", instructor_id=INSTR_ID, entryCode="C2", semester="Fall", year="2026"),
        Course(id=COURSE_3, name="Course 3", instructor_id=OTHER_ID, entryCode="C3", semester="Fall", year="2026"),
        Enrollment(student_id=INSTR_ID, course_id=COURSE_1, role="instructor"),
        Enrollment(student_id=INSTR_ID, course_id=COURSE_3, role="TA"),
        Enrollment(student_id=INSTR_ID, course_id=COURSE_2, role="student"),
    ])
    db.session.commit()
    yield
    db.session.remove()
    db.drop_all()


def test_get_courses_all(client, login_as, courses_for_listing):
    """An admin with no filter sees every course."""
    login_as(ADMIN_ID)

    resp = client.get("/courses")
    assert resp.status_code == 200
    assert {c["id"] for c in resp.json} == {COURSE_1, COURSE_2, COURSE_3}


def test_get_courses_unauthenticated(client):
    resp = client.get("/courses")
    assert resp.status_code == 401


def test_get_courses_instructor(client, login_as, courses_for_listing):
    """Lists only courses the caller teaches, whatever instructor_id says."""
    login_as(INSTR_ID)

    resp = client.get("/courses?instructor_id=someone-else")
    assert resp.status_code == 200
    assert {c["id"] for c in resp.json} == {COURSE_1, COURSE_3}


# ---------------------------------------------------------------------------
# Negative-path auth tests (session-based guards)
# ---------------------------------------------------------------------------

def test_delete_assignment_unauthenticated(client):
    resp = client.delete("/delete_assignment?assignment_id=assign-id")
    assert resp.status_code == 401
    assert "Not authenticated" in resp.json["message"]


def test_delete_assignment_student_forbidden(client, mocker):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_assignment = Assignment(id="assign-id", course_id="course-uuid")
    mock_enrollment = mocker.Mock()
    mock_enrollment.role = "student"
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        mock_enrollment,
    ]
    with client.session_transaction() as sess:
        sess["user_id"] = "student-uuid"
    resp = client.delete("/delete_assignment?assignment_id=assign-id")
    assert resp.status_code == 403
    assert "Only instructors" in resp.json["message"]


def test_delete_submissions_unauthenticated(client):
    resp = client.delete("/delete_submissions?assignment_id=assign-id")
    assert resp.status_code == 401
    assert "Not authenticated" in resp.json["message"]


def test_delete_submissions_ta_forbidden(client, mocker):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_assignment = Assignment(id="assign-id", course_id="course-uuid")
    mock_enrollment = mocker.Mock()
    mock_enrollment.role = "ta"
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        mock_assignment,
        mock_enrollment,
    ]
    with client.session_transaction() as sess:
        sess["user_id"] = "ta-uuid"
    resp = client.delete("/delete_submissions?assignment_id=assign-id")
    assert resp.status_code == 403
    assert "Only instructors" in resp.json["message"]


def test_delete_submissions_assignment_not_found(client, mocker):
    """Regression test: previously the auth check was skipped entirely when
    the assignment didn't exist, allowing submissions to be deleted with no
    authorization check at all."""
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_delete = mocker.patch("routes.assignment.db.session.delete")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    with client.session_transaction() as sess:
        sess["user_id"] = "student-uuid"

    resp = client.delete("/delete_submissions?assignment_id=notfound-id")
    assert resp.status_code == 404
    assert "Assignment not found" in resp.json["message"]
    mock_delete.assert_not_called()


def test_create_assignment_unauthenticated(client):
    resp = client.post("/create_assignment", json={
        "name": "New Assignment",
        "course_id": "course-uuid",
    })
    assert resp.status_code == 401
    assert "Not authenticated" in resp.json["message"]


def test_create_assignment_student_forbidden(client, mocker, login_as):
    _mock_course_role(mocker, role="student")
    login_as("student-uuid")

    resp = client.post("/create_assignment", json={
        "name": "New Assignment",
        "course_id": "course-uuid",
    })

    assert resp.status_code == 403
    assert "Only instructors or TAs" in resp.json["message"]


def test_create_assignment_ta_allowed(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = None
    mocker.patch("routes.assignment.db.session.add")
    mocker.patch("routes.assignment.db.session.commit")

    new_assignment = Assignment(id="123", name="New Assignment", course_id="course-uuid")
    mock_query.return_value.filter_by.return_value.first.return_value = new_assignment
    _mock_course_role(mocker, role="ta")
    login_as("ta-uuid")

    resp = client.post("/create_assignment", json={
        "name": "New Assignment",
        "course_id": "course-uuid",
    })

    assert resp.status_code == 200
    assert resp.json["id"] == "123"


def test_update_assignment_unauthenticated(client):
    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid",
        "name": "Updated",
        "course_id": "course-uuid",
    })
    assert resp.status_code == 401
    assert "Not authenticated" in resp.json["message"]


def test_update_assignment_student_forbidden(client, mocker, login_as):
    _mock_course_role(mocker, role="student")
    login_as("student-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid",
        "name": "Updated",
        "course_id": "course-uuid",
    })

    assert resp.status_code == 403
    assert "Only instructors or TAs" in resp.json["message"]


def test_duplicate_assignment_student_forbidden(client, mocker, login_as):
    _mock_course_role(mocker, role="student")
    login_as("student-uuid")

    resp = client.post("/duplicate_assignment", json={
        "oldAssignmentId": "old-id",
        "newAssignmentTitle": "New Title",
        "currentCourseId": "course-uuid",
    })

    assert resp.status_code == 403
    assert "Only instructors or TAs" in resp.json["message"]


def test_create_extension_unauthenticated(client):
    resp = client.post("/create_extension", json={
        "assignment_id": "assign-id",
        "student_id": "student-id",
    })
    assert resp.status_code == 401
    assert "Not authenticated" in resp.json["message"]


def test_create_extension_student_forbidden(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = Assignment(
        id="assign-id", course_id="course-uuid"
    )
    _mock_course_role(mocker, role="student")
    login_as("student-uuid")

    resp = client.post("/create_extension", json={
        "assignment_id": "assign-id",
        "student_id": "student-id",
    })

    assert resp.status_code == 403
    assert "Only instructors or TAs" in resp.json["message"]


def test_delete_extension_unauthenticated(client):
    resp = client.delete("/delete_extension?extension_id=ext-id")
    assert resp.status_code == 401
    assert "Not authenticated" in resp.json["message"]


def test_delete_extension_student_forbidden(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.first.side_effect = [
        AssignmentExtension(id="ext-id", assignment_id="assign-id"),
        Assignment(id="assign-id", course_id="course-uuid"),
    ]
    _mock_course_role(mocker, role="student")
    login_as("student-uuid")

    resp = client.delete("/delete_extension?extension_id=ext-id")

    assert resp.status_code == 403
    assert "Only instructors or TAs" in resp.json["message"]


def _mock_delete_assignment_lookups(mocker, assignment):
    """Wire the two filter_by().first() lookups /delete_assignment performs."""
    mock_query = mocker.patch("routes.assignment.db.session.query")
    enrollment = mocker.Mock()
    enrollment.role = "instructor"
    mock_query.return_value.filter_by.return_value.first.side_effect = [assignment, enrollment]
    mock_query.return_value.filter.return_value.all.return_value = []
    return mock_query


def test_delete_assignment_defers_teardown_until_after_commit(client, mocker):
    """Containers and archived work are destroyed only once the delete commits."""
    events = []

    assignment = Assignment(id="assign-id", course_id="course-uuid")
    assignment.container_id = "container-abc"
    _mock_delete_assignment_lookups(mocker, assignment)

    mocker.patch("routes.assignment.db.session.delete")
    mocker.patch("routes.assignment.db.session.commit", side_effect=lambda: events.append("commit"))
    mocker.patch("routes.assignment.cleanup_assignment_container",
                 side_effect=lambda cid, aid=None: events.append(("container", cid, aid)))
    mocker.patch("routes.assignment.cleanup_assignment_directories",
                 side_effect=lambda aid: events.append(("dirs", aid)))
    mocker.patch("routes.assignment.discard_container_lock",
                 side_effect=lambda aid: events.append(("lock", aid)))

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.delete("/delete_assignment?assignment_id=assign-id")

    assert resp.status_code == 200
    assert events[0] == "commit", "teardown ran before the transaction committed"
    assert ("container", "container-abc", "assign-id") in events
    assert ("dirs", "assign-id") in events
    assert ("lock", "assign-id") in events


def test_delete_assignment_commit_failure_leaves_containers_and_archives(client, mocker):
    """A rolled-back delete must not have already destroyed the data it names."""
    assignment = Assignment(id="assign-id", course_id="course-uuid")
    assignment.container_id = "container-abc"
    _mock_delete_assignment_lookups(mocker, assignment)

    mocker.patch("routes.assignment.db.session.delete")
    mocker.patch("routes.assignment.db.session.commit", side_effect=Exception("FK violation"))
    mock_rollback = mocker.patch("routes.assignment.db.session.rollback")
    cleanup_container = mocker.patch("routes.assignment.cleanup_assignment_container")
    cleanup_dirs = mocker.patch("routes.assignment.cleanup_assignment_directories")

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    resp = client.delete("/delete_assignment?assignment_id=assign-id")

    assert resp.status_code == 500
    mock_rollback.assert_called()
    cleanup_container.assert_not_called()
    cleanup_dirs.assert_not_called()


def test_cleanup_assignment_container_falls_back_to_name(mocker):
    """A container whose id was cleared but which was never removed must still go.

    reset_assignment_container has a "clearing container_id anyway" branch, and
    a daemon restart has the same effect. Deleting the assignment then called
    this with container_id=None, which returned immediately and left
    assignment_container_<id> running with nothing referencing it.
    """
    from api import models as models_module

    container = mocker.Mock()
    container.id = "container-real"

    client_mock = mocker.Mock()

    def get_by(name):
        if name == "assignment_container_assign-1":
            return container
        raise docker.errors.NotFound("no such container")

    client_mock.containers.get.side_effect = get_by
    mocker.patch("api.models.docker.from_env", return_value=client_mock)

    models_module.cleanup_assignment_container(None, "assign-1")

    container.remove.assert_called_once()


def test_cleanup_assignment_container_removes_once_when_id_and_name_agree(mocker):
    """The id and the name usually resolve to the same container - remove it once."""
    from api import models as models_module

    container = mocker.Mock()
    container.id = "container-real"

    client_mock = mocker.Mock()
    client_mock.containers.get.return_value = container
    mocker.patch("api.models.docker.from_env", return_value=client_mock)

    models_module.cleanup_assignment_container("container-real", "assign-1")

    container.remove.assert_called_once()


def test_create_assignment_saves_submission_files(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = None
    mock_add = mocker.patch("routes.assignment.db.session.add")
    mocker.patch("routes.assignment.db.session.commit")
    _mock_course_role(mocker)
    login_as("instructor-uuid")
    mock_query.return_value.filter_by.return_value.first.return_value = Assignment(
        id="123", name="A1", course_id="course-uuid", submission_files=["calculator.py"],
    )

    resp = client.post("/create_assignment", json={
        "name": "A1",
        "course_id": "course-uuid",
        "submission_files": [" calculator.py "],
    })

    assert resp.status_code == 200
    assert mock_add.call_args.args[0].submission_files == ["calculator.py"]
    assert resp.get_json()["submission_files"] == ["calculator.py"]


def test_create_assignment_rejects_invalid_submission_file(client, mocker, login_as):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter_by.return_value.one_or_none.return_value = None
    mock_add = mocker.patch("routes.assignment.db.session.add")
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.post("/create_assignment", json={
        "name": "A1",
        "course_id": "course-uuid",
        "submission_files": ["calculator"],
    })

    assert resp.status_code == 400
    assert resp.get_json()["message"] == "File name needs an extension: calculator"
    mock_add.assert_not_called()


def _mock_update_lookup(mocker, assignment):
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.first.return_value = assignment
    return mocker.patch("routes.assignment.db.session.commit")


def test_update_assignment_sets_and_clears_submission_files(client, mocker, login_as):
    assignment = Assignment(id="some-uuid", name="A1", course_id="course-uuid")
    _mock_update_lookup(mocker, assignment)
    _mock_course_role(mocker)
    login_as("instructor-uuid")
    base = {"assignment_id": "some-uuid", "name": "A1", "course_id": "course-uuid"}

    resp = client.put("/update_assignment", json={**base, "submission_files": ["spiral.py"]})
    assert resp.status_code == 200
    assert assignment.submission_files == ["spiral.py"]

    resp = client.put("/update_assignment", json=base)
    assert resp.status_code == 200
    assert assignment.submission_files == ["spiral.py"]

    resp = client.put("/update_assignment", json={**base, "submission_files": []})
    assert resp.status_code == 200
    assert assignment.submission_files is None


def test_update_assignment_rejects_unsafe_submission_file(client, mocker, login_as):
    assignment = Assignment(id="some-uuid", name="A1", course_id="course-uuid")
    commit = _mock_update_lookup(mocker, assignment)
    _mock_course_role(mocker)
    login_as("instructor-uuid")

    resp = client.put("/update_assignment", json={
        "assignment_id": "some-uuid", "name": "A1", "course_id": "course-uuid",
        "submission_files": ["../evil.py"],
    })

    assert resp.status_code == 400
    assert resp.get_json()["message"] == "Invalid file name: ../evil.py. Try evil.py."
    commit.assert_not_called()


def test_update_assignment_rejects_unknown_language(client, mocker, login_as):
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")
    login_as("instructor1")
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.first.return_value = mocker.Mock(enable_code_editor=True, allow_file_upload=True)

    response = client.put("/update_assignment", json={
        "assignment_id": "a1", "name": "A4", "course_id": "c1", "language": "cobol",
    })

    assert response.status_code == 400
    assert "language" in response.get_json()["message"]


def test_update_assignment_sets_language(client, mocker, login_as):
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")
    login_as("instructor1")
    target = mocker.Mock(enable_code_editor=True, allow_file_upload=True)
    mock_query = mocker.patch("routes.assignment.db.session.query")
    mock_query.return_value.filter.return_value.first.return_value = None
    mock_query.return_value.filter_by.return_value.first.return_value = target
    mocker.patch("routes.assignment.db.session.commit")

    response = client.put("/update_assignment", json={
        "assignment_id": "a1", "name": "A4", "course_id": "c1", "language": "Java",
    })

    assert response.status_code == 200
    assert target.language == "java"
