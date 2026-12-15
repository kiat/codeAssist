import io
import os
import shutil
import subprocess
import uuid
import csv
import uuid
import tarfile
import zipfile
import docker
import pytest
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from flask import json, session
from api import create_app, db
from api.models import Submission, Assignment, Course, Enrollment, User, SubmissionSubmitter, TestCaseResult, TestCase

import routes.submission as submission_module
from util.errors import ForbiddenError, InternalProcessingError

from routes.submission import submission
# Captured at import time, before the autouse mock below patches the name on
# the routes.submission module — lets us test the real authorization logic
# directly without fighting that fixture.
from routes.submission import _verify_student_owner as real_verify_student_owner

@pytest.fixture
def app():
    app = create_app(config_class="config.TestConfig")
    with app.app_context():
        db.create_all()  # Create the tables
        yield app
        db.drop_all()    # Clean up after tests


@pytest.fixture
def client(app):
    """A test client for the app."""
    return app.test_client()


@pytest.fixture(autouse=True)
def mock_verify_student_owner(mocker):
    """Auto-mock session-based auth in submission routes for unit tests."""
    mocker.patch("routes.submission._verify_student_owner")
    mocker.patch("routes.submission._verify_course_staff")


@pytest.fixture
def mock_user_query(mocker):
    """Mock the database query for user lookup."""
    mock_query = mocker.patch("routes.user.db.session.query")
    mock_user_schema = mocker.patch("routes.user.UserSchema")
    return mock_query, mock_user_schema


# Test cases

# Test cases for submission routes


def test_get_submissions_missing_params(client):
    """Test that missing query parameters returns a 400 error."""
    response = client.get("/get_submissions")
    assert response.status_code == 400
    data = response.get_json()
    assert data["message"] == "Missing student_id or assignment_id"

def _mock_get_submissions_query(mocker, assignment, submissions):
    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = assignment
        elif model.__name__ == "Submission":
            dummy.filter_by.return_value.all.return_value = submissions
        return dummy

    return mocker.patch("routes.submission.db.session.query", side_effect=fake_query)


def test_get_submissions_assignment_not_found(client, mocker):
    """Test /get_submissions returns 404 when the assignment doesn't exist."""
    _mock_get_submissions_query(mocker, assignment=None, submissions=[])

    response = client.get("/get_submissions?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 404
    data = response.get_json()
    assert data["message"] == "Assignment not found"


def test_get_submissions_not_found(client, mocker):
    """Test /get_submissions returns 404 when no submissions are found."""
    fake_assignment = mocker.Mock(course_id="course1")
    fake_assignment.grades_visible_to_students = True
    _mock_get_submissions_query(mocker, assignment=fake_assignment, submissions=[])

    response = client.get("/get_submissions?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 404
    data = response.get_json()
    assert data["message"] == "No submissions found for the provided student and assignment"


def test_get_submissions_success(client, mocker):
    """Test /get_submissions returns dumped submission data when submissions exist."""
    fake_assignment = mocker.Mock(course_id="course1")
    fake_assignment.grades_visible_to_students = True
    fake_submissions = [{"id": "sub1"}]
    _mock_get_submissions_query(mocker, assignment=fake_assignment, submissions=fake_submissions)
    mocker.patch("routes.submission.get_user_course_role", return_value=None)

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = [{"id": "sub1", "score": 100}]

    response = client.get("/get_submissions?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 200
    assert response.get_json() == [{"id": "sub1", "score": 100, "grades_visible": True}]


def test_get_submissions_redacts_when_held_and_unpublished(client, mocker, login_as):
    """A student listing their own submissions on a held/unpublished assignment
    must not get the real score/results/ai_feedback back (grade-hold bypass)."""
    login_as("stu1")
    fake_assignment = mocker.Mock(course_id="course1")
    fake_assignment.grades_visible_to_students = False
    fake_submissions = [{"id": "sub1"}]
    _mock_get_submissions_query(mocker, assignment=fake_assignment, submissions=fake_submissions)
    mocker.patch("routes.submission.get_user_course_role", return_value=None)

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = [{
        "id": "sub1", "score": 95, "results": "{...}", "ai_feedback": "Great job on tests 1-3!",
    }]

    response = client.get("/get_submissions?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 200
    data = response.get_json()
    assert data[0]["score"] is None
    assert data[0]["results"] is None
    assert data[0]["ai_feedback"] is None
    assert data[0]["grades_visible"] is False


# Tests for latest submission retrieval


def test_get_latest_submission_missing_params(client):
    """Test that missing parameters in /get_latest_submission returns 400."""
    response = client.get("/get_latest_submission")
    assert response.status_code == 400
    data = response.get_json()
    assert data["message"] == "Missing student_id or assignment_id"


def test_get_latest_submission_success(client, mocker):
    """Test /get_latest_submission returns the latest submission data."""
    fake_submission = {"id": "sub1", "score": 100}
    # Patch the query chain for Submission.
    fake_query = mocker.patch.object(Submission, "query", create=True)
    fake_query.filter_by.return_value.order_by.return_value.first.return_value = fake_submission

    fake_assignment = mocker.Mock(course_id="course1", hold_grades=False, grades_published=False)
    fake_assignment.grades_visible_to_students = True
    fake_assignment_query = mocker.patch.object(Assignment, "query", create=True)
    fake_assignment_query.filter_by.return_value.first.return_value = fake_assignment
    mocker.patch("routes.submission.get_user_course_role", return_value=None)

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = fake_submission

    response = client.get("/get_latest_submission?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 200
    assert response.get_json() == {**fake_submission, "grades_visible": True}


def test_get_latest_submission_not_found(client, mocker):
    """Test /get_latest_submission returns a message when no submission is found."""
    fake_query = mocker.patch.object(Submission, "query", create=True)
    fake_query.filter_by.return_value.order_by.return_value.first.return_value = None

    fake_assignment = mocker.Mock(course_id="course1", hold_grades=False, grades_published=False)
    fake_assignment_query = mocker.patch.object(Assignment, "query", create=True)
    fake_assignment_query.filter_by.return_value.first.return_value = fake_assignment

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = None

    response = client.get("/get_latest_submission?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 200
    assert response.get_json() == {"message": "No submissions found", "data": None}


def test_get_latest_submission_assignment_not_found(client, mocker):
    """Test /get_latest_submission 404s when the assignment itself doesn't exist."""
    fake_assignment_query = mocker.patch.object(Assignment, "query", create=True)
    fake_assignment_query.filter_by.return_value.first.return_value = None

    response = client.get("/get_latest_submission?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 404
    data = response.get_json()
    assert data["message"] == "Assignment not found"


# Tests for deleting a submission


def test_delete_submission_missing_id(client):
    """Test /delete_submission returns error when submission_id is missing."""
    response = client.delete("/delete_submission")
    assert response.status_code == 400
    data = response.get_json()
    assert data["message"] == "Missing submission_id"


# Tests for activating a submission


def test_activate_submission_missing_params(client):
    """Test /activate_submission returns error if required fields are missing."""
    payload = {"submission_id": "sub1", "student_id": "stu1"}  # missing assignment_id
    response = client.post("/activate_submission", json=payload)
    assert response.status_code == 400
    data = response.get_json()
    assert data["message"] == "Missing submission_id, student_id, or assignment_id"


def test_activate_submission_success(client, mocker):
    """Test /activate_submission successfully activates a submission."""
    payload = {"submission_id": "sub1", "student_id": "stu1", "assignment_id": "assgn1"}

    fake_submission = mocker.Mock(student_id="stu1", assignment_id="assgn1", status="graded")
    mocker.patch("routes.submission.db.session.get", return_value=fake_submission)

    # Patch the query call chain used in the route.
    # Here we simulate that the query returns an object that supports update()
    fake_old_query = mocker.patch("routes.submission.db.session.query")
    fake_old = mocker.Mock()
    fake_old.update.return_value = None
    fake_old_query.return_value.filter_by.return_value = fake_old

    mock_commit = mocker.patch("routes.submission.db.session.commit")

    response = client.post("/activate_submission", json=payload)
    assert response.status_code == 200
    data = response.get_json()
    assert data["message"] == "Submission activated successfully"
    mock_commit.assert_called_once()


# Tests for retrieving results


def test_get_results_success(client, mocker):
    """Test /get_results returns submission results for a valid user email."""
    fake_student = mocker.Mock()
    fake_student.id = "stu1"
    fake_submission_data = [{"id": "sub1", "score": 100}]

    # We need to differentiate between the two query calls:
    # one for User and one for Submission.
    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "User":
            dummy.filter_by.return_value.first.return_value = fake_student
        elif model.__name__ == "Submission":
            dummy.filter_by.return_value.order_by.return_value.limit.return_value = fake_submission_data
        return dummy

    mocker.patch("routes.submission.db.session.query", side_effect=fake_query)

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = fake_submission_data

    response = client.get("/get_results?email=test@example.com&assignment_id=assgn1")
    assert response.status_code == 200
    assert response.get_json() == fake_submission_data


# Tests for testing submission details


def test_get_submission_details_missing_id(client):
    """Test /get_submission_details returns error when submission_id is missing."""
    response = client.get("/get_submission_details")
    assert response.status_code == 400
    data = response.get_json()
    assert data["message"] == "Missing submission id"


def test_get_submission_details_success(client, mocker):
    """Test /get_submission_details returns submission details when found."""
    # Mock submission with student_id and assignment_id for _verify_student_owner
    fake_submission = mocker.Mock()
    fake_submission.id = "sub1"
    fake_submission.student_id = "stu1"
    fake_submission.assignment_id = "assgn1"
    fake_submission.score = 100
    fake_submission_dumped = {"id": "sub1", "score": 100}
    dummy_query = mocker.patch("routes.submission.db.session.query")
    dummy_query.return_value.filter_by.return_value.first.return_value = fake_submission

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = fake_submission_dumped

    response = client.get("/get_submission_details?submission_id=sub1")
    assert response.status_code == 200
    assert response.get_json() == fake_submission_dumped


# Tests for grade-visibility redaction (Publish Grades feature)


# Tests for Assignment.grades_visible_to_students


@pytest.mark.parametrize("hold_grades,grades_published,expected", [
    (False, False, True),
    (False, True, True),
    (True, False, False),
    (True, True, True),
])
def test_grades_visible_to_students_property(app, hold_grades, grades_published, expected):
    """Exercises the real property (not a Mock stub) so an inverted expression
    would actually fail this test."""
    with app.app_context():
        assignment = Assignment(
            id=str(uuid.uuid4()),
            name="Test Assignment",
            course_id=str(uuid.uuid4()),
            hold_grades=hold_grades,
            grades_published=grades_published,
        )
        assert assignment.grades_visible_to_students is expected


def _mock_submission_and_assignment_query(mocker, submission, assignment):
    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Submission":
            dummy.filter_by.return_value.first.return_value = submission
        elif model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = assignment
        return dummy

    return mocker.patch("routes.submission.db.session.query", side_effect=fake_query)


def test_get_submission_details_redacts_when_held_and_unpublished(client, mocker, login_as):
    """Student sees no score/results before an assignment's grades are published."""
    login_as("stu1")
    fake_submission = mocker.Mock(id="sub1", student_id="stu1", assignment_id="assgn1")
    fake_assignment = mocker.Mock(course_id="course1", hold_grades=True, grades_published=False)
    fake_assignment.grades_visible_to_students = False

    _mock_submission_and_assignment_query(mocker, fake_submission, fake_assignment)
    mocker.patch("routes.submission.get_user_course_role", return_value=None)

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = {
        "id": "sub1", "score": 95, "results": "{...}", "ai_feedback": "Great job on tests 1-3!",
    }

    response = client.get("/get_submission_details?submission_id=sub1")
    assert response.status_code == 200
    data = response.get_json()
    assert data["score"] is None
    assert data["results"] is None
    assert data["ai_feedback"] is None
    assert data["grades_visible"] is False


def test_get_submission_details_visible_when_not_held(client, mocker, login_as):
    """Regression: a normal (not held) assignment shows the score immediately."""
    login_as("stu1")
    fake_submission = mocker.Mock(id="sub1", student_id="stu1", assignment_id="assgn1")
    fake_assignment = mocker.Mock(course_id="course1", hold_grades=False, grades_published=False)
    fake_assignment.grades_visible_to_students = True

    _mock_submission_and_assignment_query(mocker, fake_submission, fake_assignment)
    mocker.patch("routes.submission.get_user_course_role", return_value=None)

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = {
        "id": "sub1", "score": 95, "results": "{...}", "ai_feedback": "Great job on tests 1-3!",
    }

    response = client.get("/get_submission_details?submission_id=sub1")
    assert response.status_code == 200
    data = response.get_json()
    assert data["score"] == 95
    assert data["results"] == "{...}"
    assert data["ai_feedback"] == "Great job on tests 1-3!"
    assert data["grades_visible"] is True


def test_get_submission_details_staff_always_sees_score(client, mocker, login_as):
    """Staff (instructor/TA) always see the full submission regardless of publish state."""
    login_as("ta1")
    fake_submission = mocker.Mock(id="sub1", student_id="stu1", assignment_id="assgn1")
    fake_assignment = mocker.Mock(course_id="course1", hold_grades=True, grades_published=False)
    fake_assignment.grades_visible_to_students = False

    _mock_submission_and_assignment_query(mocker, fake_submission, fake_assignment)
    mocker.patch("routes.submission.get_user_course_role", return_value="ta")

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = {
        "id": "sub1", "score": 95, "results": "{...}", "ai_feedback": "Great job on tests 1-3!",
    }

    response = client.get("/get_submission_details?submission_id=sub1")
    assert response.status_code == 200
    data = response.get_json()
    assert data["score"] == 95
    assert data["ai_feedback"] == "Great job on tests 1-3!"
    assert data["grades_visible"] is True


# Tests for /publish_grades


def test_publish_grades_missing_params(client):
    response = client.post("/publish_grades", json={"assignment_id": "assgn1"})
    assert response.status_code == 400
    assert response.get_json()["message"] == "Missing assignment_id or published (boolean)"


def test_publish_grades_assignment_not_found(client, mocker):
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    response = client.post("/publish_grades", json={"assignment_id": "assgn1", "published": True})
    assert response.status_code == 404
    assert response.get_json()["message"] == "Assignment not found"


def test_publish_grades_forbidden_for_student(client, mocker, login_as):
    login_as("stu1")
    fake_assignment = mocker.Mock(id="assgn1", course_id="course1")
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = fake_assignment
    mocker.patch("util.auth.get_user_course_role", return_value="student")

    response = client.post("/publish_grades", json={"assignment_id": "assgn1", "published": True})
    assert response.status_code == 403


def test_publish_grades_rejects_non_held_assignment(client, mocker, login_as):
    login_as("instructor1")
    fake_assignment = mocker.Mock(id="assgn1", course_id="course1", hold_grades=False)
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = fake_assignment
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")

    response = client.post("/publish_grades", json={"assignment_id": "assgn1", "published": True})
    assert response.status_code == 400
    assert response.get_json()["message"] == "This assignment is not holding grades"


def test_publish_grades_success_publishes_and_stamps_timestamp(client, mocker, login_as):
    login_as("instructor1")
    fake_assignment = mocker.Mock(
        id="assgn1", course_id="course1", hold_grades=True,
        grades_published=False, grades_published_at=None,
    )
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = fake_assignment
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")
    mock_commit = mocker.patch("routes.submission.db.session.commit")

    response = client.post("/publish_grades", json={"assignment_id": "assgn1", "published": True})
    assert response.status_code == 200
    data = response.get_json()
    assert data["grades_published"] is True
    assert data["grades_published_at"] is not None
    assert fake_assignment.grades_published is True
    assert fake_assignment.grades_published_at is not None
    mock_commit.assert_called_once()


def test_publish_grades_unpublish_clears_timestamp(client, mocker, login_as):
    login_as("instructor1")
    fake_assignment = mocker.Mock(id="assgn1", course_id="course1", hold_grades=True, grades_published=True)
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = fake_assignment
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")
    mocker.patch("routes.submission.db.session.commit")

    response = client.post("/publish_grades", json={"assignment_id": "assgn1", "published": False})
    assert response.status_code == 200
    data = response.get_json()
    assert data["grades_published"] is False
    assert data["grades_published_at"] is None
    assert fake_assignment.grades_published is False
    assert fake_assignment.grades_published_at is None


def test_rerun_submission_autograder_missing_id(client):
    response = client.post("/rerun_submission_autograder", json={})

    assert response.status_code == 400
    assert response.get_json()["message"] == "Missing submission_id"


def _mock_rerun_submission_and_assignment(mocker, student_id="student-uuid", autograder_image_name=""):
    existing_submission = mocker.Mock()
    existing_submission.id = "sub1"
    existing_submission.assignment_id = "assgn1"
    existing_submission.student_id = student_id

    assignment = mocker.Mock()
    assignment.id = "assgn1"
    assignment.course_id = "course-uuid"
    assignment.autograder_image_name = autograder_image_name

    def fake_get(model, item_id):
        if model.__name__ == "Submission":
            return existing_submission
        if model.__name__ == "Assignment":
            return assignment
        return None

    mocker.patch("routes.submission.db.session.get", side_effect=fake_get)
    return existing_submission, assignment


def test_rerun_submission_autograder_requires_configured_autograder(client, mocker):
    _mock_rerun_submission_and_assignment(mocker, student_id="student-uuid")

    with client.session_transaction() as sess:
        sess["user_id"] = "student-uuid"

    response = client.post(
        "/rerun_submission_autograder",
        json={"submission_id": "sub1"},
    )

    assert response.status_code == 400
    assert "No autograder configured" in response.get_json()["message"]


def test_rerun_submission_autograder_unauthenticated(client, mocker):
    _mock_rerun_submission_and_assignment(mocker)

    response = client.post(
        "/rerun_submission_autograder",
        json={"submission_id": "sub1"},
    )

    assert response.status_code == 401
    assert "Not authenticated" in response.get_json()["message"]


def test_rerun_submission_autograder_forbidden_other_student(client, mocker):
    _mock_rerun_submission_and_assignment(mocker, student_id="owner-uuid")

    with client.session_transaction() as sess:
        sess["user_id"] = "other-student-uuid"

    response = client.post(
        "/rerun_submission_autograder",
        json={"submission_id": "sub1"},
    )

    assert response.status_code == 403
    assert "Not authorized" in response.get_json()["message"]


def test_rerun_submission_autograder_redacts_held_grades(client, mocker):
    """A student rerunning the autograder on a held/unpublished assignment must
    not get the real score/results back in the response (grade-hold bypass)."""
    existing_submission, assignment = _mock_rerun_submission_and_assignment(
        mocker, student_id="student-uuid", autograder_image_name="grader-image"
    )
    existing_submission.student_code_file = b"print('hi')"
    existing_submission.file_name = "main.py"
    assignment.autograder_timeout = 60
    assignment.ai_feedback_enabled = False
    assignment.grades_visible_to_students = False

    mocker.patch("routes.submission.get_user_course_role", return_value=None)
    mocker.patch("routes.submission.db.session.commit")

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = {
        "id": "sub1",
        "score": 88,
        "results": '{"score": 88}',
        "ai_feedback": "Great job on tests 1-3!",
    }

    fake_container = mocker.Mock()
    fake_container.exec_run.return_value = mocker.Mock(
        exit_code=0, output=b'{"score": 88, "execution_time": 2.5}'
    )
    fake_docker_client = mocker.Mock()
    fake_docker_client.containers.run.return_value = fake_container
    mocker.patch("routes.submission.get_docker_client", return_value=fake_docker_client)

    mocker.patch(
        "routes.submission.subprocess.run",
        return_value=mocker.Mock(returncode=0),
    )

    with client.session_transaction() as sess:
        sess["user_id"] = "student-uuid"

    response = client.post(
        "/rerun_submission_autograder",
        json={"submission_id": "sub1"},
    )

    assert response.status_code == 200
    submission_data = response.get_json()["submission"]
    assert submission_data["score"] is None
    assert submission_data["results"] is None
    assert submission_data["ai_feedback"] is None
    assert submission_data["grades_visible"] is False


#  Tests for getting active submission


def test_get_active_submission_success(client, mocker):
    """Test /get_active_submission returns active submission details."""
    fake_submission = {"id": "sub1", "active": True}
    fake_assignment = mocker.Mock(course_id="course1", hold_grades=False, grades_published=False)
    fake_assignment.grades_visible_to_students = True

    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = fake_assignment
        elif model.__name__ == "Submission":
            dummy.filter_by.return_value.first.return_value = fake_submission
        return dummy

    mocker.patch("routes.submission.db.session.query", side_effect=fake_query)
    mocker.patch("routes.submission.get_user_course_role", return_value=None)

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = fake_submission

    response = client.get("/get_active_submission?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 200
    assert response.get_json() == {**fake_submission, "grades_visible": True}


def test_get_active_submission_not_found(client, mocker):
    """Test /get_active_submission returns message when no active submission exists."""
    fake_assignment = mocker.Mock(course_id="course1", hold_grades=False, grades_published=False)

    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = fake_assignment
        elif model.__name__ == "Submission":
            dummy.filter_by.return_value.first.return_value = None
        return dummy

    mocker.patch("routes.submission.db.session.query", side_effect=fake_query)

    response = client.get("/get_active_submission?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 200
    assert response.get_json() == {"message": "No active submission found", "data": None}


def test_get_active_submission_assignment_not_found(client, mocker):
    """Test /get_active_submission 404s when the assignment itself doesn't exist."""
    dummy_query = mocker.patch("routes.submission.db.session.query")
    dummy_query.return_value.filter_by.return_value.first.return_value = None

    response = client.get("/get_active_submission?student_id=stu1&assignment_id=assgn1")
    assert response.status_code == 404
    data = response.get_json()
    assert data["message"] == "Assignment not found"


# Edge cases to add in route implementations


def test_upload_submission_missing_file(client):
    """Test /upload_submission returns error when file is missing."""
    # Note: Depending on your app error handling, this might raise an exception.
    response = client.post("/upload_submission", data={})
    # We expect a 400 error for missing file
    assert response.status_code == 400


def test_upload_over_max_content_length_is_a_json_413(app, client):
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
    response = client.post(
        "/upload_submission",
        data={"file": (io.BytesIO(b"x" * (2 * 1024 * 1024)), "big.py")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 413
    assert response.get_json() == {"message": "Upload is too large (limit 1 MB)"}


def _cleanup_submission_dirs(assignment_id):
    """Remove any runs/ and archive/ directories a test created for assignment_id."""
    backend_routes_dir = os.path.dirname(os.path.abspath(submission_module.__file__))
    for subtree in ("runs", "archive"):
        path = os.path.join(backend_routes_dir, "upload_autograder", subtree, assignment_id)
        shutil.rmtree(path, ignore_errors=True)


def _mock_assignment_lookups(mocker, fake_assignment):
    """Mock the Assignment/AssignmentExtension/Submission queries upload_submission makes."""
    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = fake_assignment
        elif model.__name__ == "AssignmentExtension":
            dummy.filter_by.return_value.first.return_value = None
        elif model.__name__ == "Submission":
            dummy.filter_by.return_value.count.return_value = 0
        return dummy

    mocker.patch("routes.submission.db.session.query", side_effect=fake_query)
    mocker.patch("routes.submission.db.session.add")
    mocker.patch("routes.submission.db.session.commit")


def test_upload_submission_no_autograder_archives_staged_files(client, mocker):
    """Test /upload_submission archives the staged files when no autograder is configured."""
    assignment_id = str(uuid.uuid4())
    student_id = str(uuid.uuid4())

    fake_assignment = mocker.Mock()
    fake_assignment.allow_file_upload = True
    fake_assignment.published = True
    fake_assignment.published_date = None
    fake_assignment.due_date = None
    fake_assignment.late_due_date = None
    fake_assignment.late_submission = False
    fake_assignment.autograder_image_name = ""

    _mock_assignment_lookups(mocker, fake_assignment)

    try:
        response = client.post(
            "/upload_submission",
            data={
                "assignment_id": assignment_id,
                "student_id": student_id,
                "file": (io.BytesIO(b"print('hello')"), "solution.py"),
            },
        )

        assert response.status_code == 200
        submission_id = response.get_json()["submissionID"]

        archived_path = submission_module.archive_dir(assignment_id, submission_id)
        assert os.path.isdir(archived_path)
        assert set(os.listdir(archived_path)) == {"solution.py"}

        # The temporary staging directory should be removed.
        staging_dir = os.path.join(
            os.path.dirname(os.path.abspath(submission_module.__file__)),
            "upload_autograder", "runs", assignment_id, "submission", submission_id,
        )
        assert not os.path.exists(staging_dir)
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_delete_submission_not_found(client, mocker):
    """Test /delete_submission returns 404 when the submission is not found."""
    # Patch the get method to return None.
    # mocker.patch("routes.submission.Submission.query.get", return_value=None)
    mocker.patch(
    "routes.submission.db.session.get",
    return_value=None
)
    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    response = client.delete("/delete_submission?submission_id=123")
    assert response.status_code == 404
    data = response.get_json()
    assert data["message"] == "No submission found to delete"


def test_upload_assignment_autograder_missing_file(client):
    """Test that /upload_assignment_autograder returns an error message when the file is missing."""
    response = client.post("/upload_assignment_autograder", data={})
    assert response.status_code == 400
    data = response.get_json(silent=True)
    
    if data is not None and "error" in data:
        error_message = data["error"]
    else:
        error_message = response.get_data(as_text=True)
    
    assert "No file part" in error_message


def _test_autograder_form(**fields):
    return {
        "submission_file": (io.BytesIO(b"print('hi')"), "calculator.py"),
        "autograder_zip": (io.BytesIO(b"PK"), "autograder.zip"),
        **fields,
    }


def test_test_autograder_submission_unauthenticated(client, mocker):
    build = mocker.patch("routes.submission.get_docker_client")

    response = client.post(
        "/test_autograder_submission",
        data=_test_autograder_form(course_id="course1"),
        content_type="multipart/form-data",
    )
    assert response.status_code == 401
    build.assert_not_called()


def test_test_autograder_submission_forbidden_for_student(client, mocker, login_as):
    login_as("stu1")
    fake_assignment = mocker.Mock(id="assgn1", course_id="course1")
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = fake_assignment
    role = mocker.patch("util.auth.get_user_course_role", return_value="student")
    build = mocker.patch("routes.submission.get_docker_client")

    response = client.post(
        "/test_autograder_submission",
        data=_test_autograder_form(assignment_id="assgn1"),
        content_type="multipart/form-data",
    )
    assert response.status_code == 403
    role.assert_called_once_with("stu1", "course1")
    build.assert_not_called()


def test_test_autograder_submission_forbidden_on_other_course(client, mocker, login_as):
    login_as("instructor1")
    mocker.patch("util.auth.get_user_course_role", return_value=None)
    build = mocker.patch("routes.submission.get_docker_client")

    response = client.post(
        "/test_autograder_submission",
        data=_test_autograder_form(course_id="someone_elses_course"),
        content_type="multipart/form-data",
    )
    assert response.status_code == 403
    build.assert_not_called()


def test_test_autograder_submission_assignment_not_found(client, mocker, login_as):
    login_as("instructor1")
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    response = client.post(
        "/test_autograder_submission",
        data=_test_autograder_form(assignment_id="missing"),
        content_type="multipart/form-data",
    )
    assert response.status_code == 404


def test_test_autograder_submission_requires_course_or_assignment(client, login_as):
    login_as("instructor1")

    response = client.post(
        "/test_autograder_submission",
        data=_test_autograder_form(),
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert response.get_json()["message"] == "Missing assignment_id or course_id"


@pytest.mark.parametrize("role", ["instructor", "ta"])
def test_test_autograder_submission_allows_staff(client, mocker, login_as, role):
    login_as("staff1")
    mocker.patch("util.auth.get_user_course_role", return_value=role)
    docker_client = mocker.patch("routes.submission.get_docker_client").return_value
    container = docker_client.containers.run.return_value
    container.exec_run.side_effect = [
        SimpleNamespace(exit_code=0, output=b""),
        SimpleNamespace(exit_code=0, output=b'{"score": 10, "tests": []}'),
    ]

    response = client.post(
        "/test_autograder_submission",
        data=_test_autograder_form(course_id="course1"),
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    assert response.get_json()["score"] == 10
    docker_client.images.build.assert_called_once()
    container.remove.assert_called_once()


def test_delete_submission_success(client, mocker):
    """Test /delete_submission successfully deletes a submission."""
    fake_submission = mocker.Mock(assignment_id="assign-1")
    fake_assignment = mocker.Mock(course_id="course-uuid")

    # Patch the get method on the api.db.session instead of routes.submission.db.session.get
    fake_get = mocker.patch("api.db.session.get", side_effect=[fake_submission, fake_assignment])
    mock_delete = mocker.patch("routes.submission.db.session.delete")
    mock_commit = mocker.patch("routes.submission.db.session.commit")
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    response = client.delete("/delete_submission?submission_id=123")
    assert response.status_code == 200
    data = response.get_json()
    assert data["message"] == "Submission successfully deleted"

    fake_get.assert_any_call(Submission, "123")
    mock_delete.assert_called_once_with(fake_submission)
    mock_commit.assert_called_once()

def test_get_active_submission_missing_params(client):
    response = client.get("/get_active_submission")
    assert response.status_code == 400

    data = response.get_json(silent=True)
    assert data is not None, "Expected a valid JSON response"
    assert data["message"] == "not sufficient details"


# Tests for /get_grade_statistics


def _make_assignment(autograder_points=100):
    assignment = Assignment(
        id=str(uuid.uuid4()),
        name="Test Assignment",
        course_id=str(uuid.uuid4()),
        autograder_points=autograder_points,
    )
    db.session.add(assignment)
    db.session.commit()
    return assignment


def _make_submission(assignment_id, score, active=True, results=None):
    sub = Submission(
        id=str(uuid.uuid4()),
        file_name="solution.py",
        submission_number=1,
        student_id=str(uuid.uuid4()),
        assignment_id=assignment_id,
        student_code_file=b"",
        score=score,
        active=active,
        completed=True,
        results=json.dumps(results).encode("utf-8") if results is not None else None,
    )
    db.session.add(sub)
    db.session.commit()
    return sub


def test_get_grade_statistics_missing_assignment_id(client):
    response = client.get("/get_grade_statistics")
    assert response.status_code == 400
    assert response.get_json()["message"] == "Missing assignment_id"


def test_get_grade_statistics_assignment_not_found(client, mocker):
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    response = client.get("/get_grade_statistics?assignment_id=missing")
    assert response.status_code == 404
    assert response.get_json()["message"] == "Assignment not found"


def test_get_grade_statistics_forbidden(client, mocker):
    from util.errors import ForbiddenError
    mocker.patch(
        "routes.submission._verify_course_staff",
        side_effect=ForbiddenError("Only course staff or administrators can perform this action"),
    )

    response = client.get("/get_grade_statistics?assignment_id=assgn1")
    assert response.status_code == 403


def test_get_grade_statistics_no_graded_submissions(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=100).id

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["count"] == 0
        assert data["mean"] is None
        assert data["median"] is None
        assert data["min"] is None
        assert data["max"] is None
        assert data["stdev"] is None
        assert data["histogram"] == []


def test_get_grade_statistics_ignores_active_but_ungraded(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=100).id
        _make_submission(assignment_id, score=None, active=True)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        assert response.get_json()["count"] == 0


def test_get_grade_statistics_ignores_inactive_submissions(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=100).id
        _make_submission(assignment_id, score=90, active=True)
        _make_submission(assignment_id, score=10, active=False)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["count"] == 1
        assert data["mean"] == 90
        assert data["max"] == 90
        assert data["min"] == 90


def test_get_grade_statistics_success_percentage_mode(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=100).id
        for score in [50, 60, 70, 85, 95, 100]:
            _make_submission(assignment_id, score=score, active=True)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["count"] == 6
        assert data["mean"] == pytest.approx(76.67, abs=0.01)
        assert data["median"] == 77.5
        assert data["min"] == 50
        assert data["max"] == 100
        assert data["mode"] == "percentage"

        buckets_by_label = {b["label"]: b["count"] for b in data["histogram"]}
        assert buckets_by_label["50-60%"] == 1
        assert buckets_by_label["60-70%"] == 1
        assert buckets_by_label["70-80%"] == 1
        assert buckets_by_label["80-90%"] == 1
        assert buckets_by_label["90-100%"] == 2
        assert buckets_by_label["0-10%"] == 0


def test_get_grade_statistics_autograder_points_zero(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=0).id
        _make_submission(assignment_id, score=5, active=True)
        _make_submission(assignment_id, score=8, active=True)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        assert response.get_json()["mode"] == "raw"


def test_get_grade_statistics_raw_mode_no_max_points(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=None).id
        for score in [10, 20, 30]:
            _make_submission(assignment_id, score=score, active=True)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["mode"] == "raw"
        assert data["histogram"][0]["bucket_start"] == 10
        assert data["histogram"][-1]["bucket_end"] == 30


def test_get_grade_statistics_single_submission(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=None).id
        _make_submission(assignment_id, score=42, active=True)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["count"] == 1
        assert data["stdev"] == 0.0
        assert len(data["histogram"]) == 1
        assert data["histogram"][0]["count"] == 1
        assert data["histogram"][0]["bucket_start"] == 42
        assert data["histogram"][0]["bucket_end"] == 42


def test_get_grade_statistics_extra_credit_overflow_bucket(app, client):
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=100).id
        _make_submission(assignment_id, score=110, active=True)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        buckets_by_label = {b["label"]: b["count"] for b in data["histogram"]}
        assert buckets_by_label[">100%"] == 1
        assert buckets_by_label["90-100%"] == 0


def test_get_grade_statistics_boundary_score_not_misclassified_by_float_error(app, client):
    """A score exactly on a bucket boundary must land in the bucket it
    starts, not the one below it. For max_points=11, bucket_width=1.1, and
    3.3 / 1.1 evaluates to 2.9999999999999996 in floating point -- a naive
    int() truncation would misfile the boundary score into '20-30%'
    instead of '30-40%'.
    """
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=11).id
        _make_submission(assignment_id, score=3.3, active=True)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        buckets_by_label = {b["label"]: b["count"] for b in data["histogram"]}
        assert buckets_by_label["30-40%"] == 1
        assert buckets_by_label["20-30%"] == 0


def test_get_grade_statistics_uses_configured_autograder_points_as_denominator(app, client):
    """The configured autograder_points is a stable denominator: it does not
    shift as submissions arrive and is not thrown off when the autograder
    rubric changed mid-assignment. A submission whose results.json only
    totals 20 points is still scored against the assignment's configured 100.
    """
    rubric_a = {"tests": [
        {"name": "t1", "score": 15, "max_score": 20, "status": "partial"},
    ]}
    rubric_b = {"tests": [
        {"name": "t1", "score": 10, "max_score": 10, "status": "passed"},
    ]}
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=100).id
        _make_submission(assignment_id, score=15, active=True, results=rubric_a)
        _make_submission(assignment_id, score=10, active=True, results=rubric_b)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["max_points"] == 100
        assert data["mode"] == "percentage"
        buckets_by_label = {b["label"]: b["count"] for b in data["histogram"]}
        # 15/100 and 10/100 -- both in the low buckets, not diluted or inflated
        # by the differing per-submission results totals.
        assert buckets_by_label["10-20%"] == 2


def test_get_grade_statistics_falls_back_to_results_total_when_autograder_points_unset(app, client):
    """When autograder_points is unset/0 (e.g. an assignment created before
    the field existed), fall back to the total derived from a graded
    submission's own results.json.
    """
    results = {"tests": [
        {"name": "t1", "score": 10, "max_score": 10, "status": "passed"},
        {"name": "t2", "score": 15, "max_score": 20, "status": "partial"},
    ]}
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=None).id
        _make_submission(assignment_id, score=25, active=True, results=results)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["max_points"] == 30
        buckets_by_label = {b["label"]: b["count"] for b in data["histogram"]}
        assert buckets_by_label["80-90%"] == 1


def test_get_grade_statistics_falls_back_to_autograder_points_when_no_results(app, client):
    """When autograder_points is unset AND no submission has parseable
    results yet, fall back to the configured max points rather than
    reporting a max of 0.
    """
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=50).id
        _make_submission(assignment_id, score=25, active=True, results=None)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["max_points"] == 50
        buckets_by_label = {b["label"]: b["count"] for b in data["histogram"]}
        assert buckets_by_label["50-60%"] == 1


def test_get_grade_statistics_ignores_non_dict_results_blob(app, client):
    """A results blob that parses as JSON but isn't an object (e.g. "[]")
    must not break the results-derived fallback for the other submissions.
    """
    valid = {"tests": [
        {"name": "t1", "score": 40, "max_score": 40, "status": "passed"},
    ]}
    with app.app_context():
        assignment_id = _make_assignment(autograder_points=None).id
        _make_submission(assignment_id, score=0, active=True, results=[])
        _make_submission(assignment_id, score=40, active=True, results=valid)

        response = client.get(f"/get_grade_statistics?assignment_id={assignment_id}")
        assert response.status_code == 200
        assert response.get_json()["max_points"] == 40


# Tests for /export_evaluations


def test_export_evaluations_missing_assignment_id(client):
    response = client.get("/export_evaluations")
    assert response.status_code == 400
    data = response.get_json()
    assert data["message"] == "Missing assignment_id"


def test_export_evaluations_assignment_not_found(client, mocker):
    mocker.patch("routes.submission.db.session.query").return_value.filter_by.return_value.first.return_value = None
    response = client.get("/export_evaluations?assignment_id=missing-assignment")
    assert response.status_code == 404
    data = response.get_json()
    assert data["message"] == "Assignment not found"


# Tests for exporting submissions


def test_export_submissions_missing_assignment_id(client):
    """Test /export_submissions returns 400 when assignment_id is missing."""
    response = client.get("/export_submissions")
    assert response.status_code == 400
    data = response.get_json()
    assert data["message"] == "Missing assignment_id"


def test_export_submissions_assignment_not_found(client, mocker):
    """Test /export_submissions returns 404 when the assignment doesn't exist."""
    def query_side_effect(*args, **kwargs):
        mock = mocker.MagicMock()
        if args and args[0] is Assignment:
            mock.filter_by.return_value.first.return_value = None
        return mock

    mocker.patch("routes.submission.db.session.query", side_effect=query_side_effect)

    response = client.get("/export_submissions?assignment_id=assgn1")
    assert response.status_code == 404
    data = response.get_json()
    assert data["message"] == "Assignment not found"


def test_export_evaluations_no_graded_results(app, client):
    with app.app_context():
        assignment_id = str(uuid.uuid4())
        db.session.add(Assignment(id=assignment_id, name="No Results Yet", course_id=str(uuid.uuid4())))
        db.session.commit()

    response = client.get(f"/export_evaluations?assignment_id={assignment_id}")
    assert response.status_code == 200

    zf = zipfile.ZipFile(io.BytesIO(response.data))
    assert zf.namelist() == ["README.txt"]
    assert "No graded test results found" in zf.read("README.txt").decode()


def _make_student(name, email, sis_id):
    return User(
        id=str(uuid.uuid4()),
        password="pw",
        name=name,
        email_address=email,
        sis_user_id=sis_id,
        role="student",
    )


def test_export_evaluations_success(app, client):
    with app.app_context():
        assignment_id = str(uuid.uuid4())
        course_id = str(uuid.uuid4())
        instructor_id = str(uuid.uuid4())
        base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)

        alice = _make_student("Alice Example", "alice@example.com", "alice")
        bob = _make_student("Bob Example", "bob@example.com", "bob")
        carol = _make_student("Carol Example", "carol@example.com", "carol")
        # Dave is enrolled but never submits, to verify non-submitters still
        # show up in the export instead of silently disappearing.
        dave = _make_student("Dave Example", "dave@example.com", "dave")
        # Erin submitted and was graded but is no longer enrolled (dropped the
        # course). Her graded work must still appear, marked enrolled=no.
        erin = _make_student("Erin Example", "erin@example.com", "erin")
        # Mallory's display name and program output are crafted to trigger
        # spreadsheet formula injection; every dynamic cell must be neutralized.
        mallory = _make_student("=1+2 Formula", "mallory@example.com", "mallory")

        db.session.add(Course(
            id=course_id,
            name="CS 101",
            instructor_id=instructor_id,
            semester="Fall",
            year="2026",
            entryCode=f"entry-{course_id[:8]}",
        ))
        db.session.add(Assignment(id=assignment_id, name="HW1", course_id=course_id))
        db.session.add_all([alice, bob, carol, dave, erin, mallory])
        db.session.add_all([
            Enrollment(student_id=alice.id, course_id=course_id, role="student"),
            Enrollment(student_id=bob.id, course_id=course_id, role="student"),
            Enrollment(student_id=carol.id, course_id=course_id, role="student"),
            Enrollment(student_id=dave.id, course_id=course_id, role="student"),
            Enrollment(student_id=mallory.id, course_id=course_id, role="student"),
        ])

        alice_results = json.dumps({
            "tests": [
                {"name": "Evaluate 8 / 4 * 2", "number": "2.3", "status": "passed",
                 "score": 1, "max_score": 1, "output": "42", "expected_output": "42"},
                {"name": "Check submitted files", "status": "failed", "score": 0,
                 "max_score": 1, "output": "wrong", "expected_output": "hello"},
            ],
            "score": 1,
        }).encode()
        bob_results = json.dumps({
            "tests": [
                {"name": "Evaluate 8 / 4 * 2", "number": "2.3", "status": "passed",
                 "score": 1, "max_score": 1, "output": "42", "expected_output": "42"},
            ],
            "score": 1,
        }).encode()

        db.session.add(Submission(
            id=str(uuid.uuid4()),
            file_name="alice.py",
            submission_number=1,
            student_id=alice.id,
            assignment_id=assignment_id,
            student_code_file=b"print(42)",
            results=alice_results,
            active=True,
            completed=True,
            submitted_at=base_time,
        ))
        db.session.add(Submission(
            id=str(uuid.uuid4()),
            file_name="bob.py",
            submission_number=1,
            student_id=bob.id,
            assignment_id=assignment_id,
            student_code_file=b"print(42)",
            results=bob_results,
            active=True,
            completed=True,
            submitted_at=base_time + timedelta(minutes=1),
        ))
        db.session.add(Submission(
            id=str(uuid.uuid4()),
            file_name="carol.py",
            submission_number=1,
            student_id=carol.id,
            assignment_id=assignment_id,
            student_code_file=b"print(0)",
            results=b"not valid json",
            active=True,
            completed=True,
            submitted_at=base_time + timedelta(minutes=2),
        ))

        erin_results = json.dumps({
            "tests": [
                {"name": "Evaluate 8 / 4 * 2", "number": "2.3", "status": "error",
                 "score": 0, "max_score": 1,
                 "output": "=cmd|'/c calc'!A1", "expected_output": "-3+2"},
            ],
            "score": 0,
        }).encode()
        mallory_results = json.dumps({
            "tests": [
                {"name": "Evaluate 8 / 4 * 2", "number": "2.3", "status": "passed",
                 "score": 1, "max_score": 1, "output": "=2+2", "expected_output": "42"},
            ],
            "score": 1,
        }).encode()

        db.session.add(Submission(
            id=str(uuid.uuid4()),
            file_name="erin.py",
            submission_number=1,
            student_id=erin.id,
            assignment_id=assignment_id,
            student_code_file=b"print('boom')",
            results=erin_results,
            active=True,
            completed=True,
            submitted_at=base_time + timedelta(minutes=3),
        ))
        db.session.add(Submission(
            id=str(uuid.uuid4()),
            file_name="mallory.py",
            submission_number=1,
            student_id=mallory.id,
            assignment_id=assignment_id,
            student_code_file=b"print(4)",
            results=mallory_results,
            active=True,
            completed=True,
            submitted_at=base_time + timedelta(minutes=4),
        ))
        db.session.commit()

    response = client.get(f"/export_evaluations?assignment_id={assignment_id}")
    assert response.status_code == 200
    assert "HW1_evaluations.zip" in response.headers.get("Content-Disposition", "")

    zf = zipfile.ZipFile(io.BytesIO(response.data))
    # Numbered test -> filename keyed off "number", not the mangled name.
    # Unnumbered test -> falls back to the sanitized name.
    assert set(zf.namelist()) == {"Question_2.3.csv", "Check_submitted_files.csv"}

    q1_rows = list(csv.DictReader(io.StringIO(zf.read("Question_2.3.csv").decode())))
    assert q1_rows == [
        {
            "question": "Evaluate 8 / 4 * 2",
            "student_name": "'=1+2 Formula",
            "student_email": "mallory@example.com",
            "enrolled": "yes",
            "status": "passed",
            "score": "1",
            "max_score": "1",
            "output": "'=2+2",
            "expected_output": "42",
        },
        {
            "question": "Evaluate 8 / 4 * 2",
            "student_name": "Alice Example",
            "student_email": "alice@example.com",
            "enrolled": "yes",
            "status": "passed",
            "score": "1",
            "max_score": "1",
            "output": "42",
            "expected_output": "42",
        },
        {
            "question": "Evaluate 8 / 4 * 2",
            "student_name": "Bob Example",
            "student_email": "bob@example.com",
            "enrolled": "yes",
            "status": "passed",
            "score": "1",
            "max_score": "1",
            "output": "42",
            "expected_output": "42",
        },
        {
            "question": "Evaluate 8 / 4 * 2",
            "student_name": "Carol Example",
            "student_email": "carol@example.com",
            "enrolled": "yes",
            "status": "",
            "score": "",
            "max_score": "",
            "output": "",
            "expected_output": "",
        },
        {
            "question": "Evaluate 8 / 4 * 2",
            "student_name": "Dave Example",
            "student_email": "dave@example.com",
            "enrolled": "yes",
            "status": "no submission",
            "score": "",
            "max_score": "",
            "output": "",
            "expected_output": "",
        },
        {
            "question": "Evaluate 8 / 4 * 2",
            "student_name": "Erin Example",
            "student_email": "erin@example.com",
            "enrolled": "no",
            "status": "error",
            "score": "0",
            "max_score": "1",
            "output": "'=cmd|'/c calc'!A1",
            "expected_output": "'-3+2",
        },
    ]

    q2_rows = list(csv.DictReader(io.StringIO(zf.read("Check_submitted_files.csv").decode())))
    assert q2_rows == [
        {
            "question": "Check submitted files",
            "student_name": "'=1+2 Formula",
            "student_email": "mallory@example.com",
            "enrolled": "yes",
            "status": "",
            "score": "",
            "max_score": "",
            "output": "",
            "expected_output": "",
        },
        {
            "question": "Check submitted files",
            "student_name": "Alice Example",
            "student_email": "alice@example.com",
            "enrolled": "yes",
            "status": "failed",
            "score": "0",
            "max_score": "1",
            "output": "wrong",
            "expected_output": "hello",
        },
        {
            "question": "Check submitted files",
            "student_name": "Bob Example",
            "student_email": "bob@example.com",
            "enrolled": "yes",
            "status": "",
            "score": "",
            "max_score": "",
            "output": "",
            "expected_output": "",
        },
        {
            "question": "Check submitted files",
            "student_name": "Carol Example",
            "student_email": "carol@example.com",
            "enrolled": "yes",
            "status": "",
            "score": "",
            "max_score": "",
            "output": "",
            "expected_output": "",
        },
        {
            "question": "Check submitted files",
            "student_name": "Dave Example",
            "student_email": "dave@example.com",
            "enrolled": "yes",
            "status": "no submission",
            "score": "",
            "max_score": "",
            "output": "",
            "expected_output": "",
        },
        {
            "question": "Check submitted files",
            "student_name": "Erin Example",
            "student_email": "erin@example.com",
            "enrolled": "no",
            "status": "",
            "score": "",
            "max_score": "",
            "output": "",
            "expected_output": "",
        },
    ]


def test_export_submissions_no_active_submissions(client, mocker):
    """Test /export_submissions returns an empty zip with a README when there are no active submissions."""
    fake_assignment = SimpleNamespace(id="assgn1", name="HW1")

    def query_side_effect(*args, **kwargs):
        mock = mocker.MagicMock()
        if args and args[0] is Assignment:
            mock.filter_by.return_value.first.return_value = fake_assignment
        return mock

    mocker.patch("routes.submission.db.session.query", side_effect=query_side_effect)

    mock_submission_query = mocker.patch.object(Submission, "query", create=True)
    mock_submission_query.filter_by.return_value.order_by.return_value.all.return_value = []

    response = client.get("/export_submissions?assignment_id=assgn1")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(response.data)) as zf:
        assert zf.namelist() == ["README.txt"]
        assert b"No active submissions" in zf.read("README.txt")


def test_export_submissions_success(client, mocker):
    """Test /export_submissions streams back a valid zip with the expected entries."""
    fake_assignment = SimpleNamespace(id="assgn1", name="HW1")
    fake_student = SimpleNamespace(
        id="stu1", name="Jane Doe", email_address="jane@example.com", sis_user_id="jdoe123"
    )
    fake_results = {
        "tests": [{"name": "case 1", "score": 1, "max_score": 1, "status": "passed"}],
        "score": 95.0,
        "execution_time": 1.23,
    }
    fake_ai_feedback = {
        "insights": ["Great job"],
        "annotations": [{"pattern": "print", "comment": "Readable output"}],
    }
    fake_submission = SimpleNamespace(
        id="sub1",
        student_id="stu1",
        assignment_id="assgn1",
        file_name="main.py",
        submission_number=1,
        submitted_at=None,
        student_code_file=b"print('hi')",
        results=json.dumps(fake_results).encode(),
        score=95.0,
        execution_time=1.23,
        active=True,
        completed=True,
        ai_feedback=json.dumps(fake_ai_feedback),
    )

    user_mock = mocker.MagicMock()
    user_mock.filter_by.return_value.first.return_value = fake_student
    user_mock.filter.return_value.all.return_value = [fake_student]

    assignment_mock = mocker.MagicMock()
    assignment_mock.filter_by.return_value.first.return_value = fake_assignment

    submitter_mock = mocker.MagicMock()
    submitter_mock.filter_by.return_value.all.return_value = []

    testcase_join_mock = mocker.MagicMock()
    testcase_join_mock.join.return_value.filter.return_value.all.return_value = []

    def query_side_effect(*args, **kwargs):
        if args and args[0] is Assignment:
            return assignment_mock
        if args and args[0] is User:
            return user_mock
        if args and args[0] is SubmissionSubmitter:
            return submitter_mock
        if args and args[0] is TestCaseResult:
            return testcase_join_mock
        return mocker.MagicMock()

    mocker.patch("routes.submission.db.session.query", side_effect=query_side_effect)

    mock_submission_query = mocker.patch.object(Submission, "query", create=True)
    mock_submission_query.filter_by.return_value.order_by.return_value.all.return_value = [
        fake_submission
    ]

    response = client.get("/export_submissions?assignment_id=assgn1")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/zip"
    assert "attachment" in response.headers["Content-Disposition"]

    with zipfile.ZipFile(io.BytesIO(response.data)) as zf:
        names = zf.namelist()
        assert "jdoe123/main.py" in names
        assert "jdoe123/metadata.json" in names
        assert "jdoe123/results.json" in names
        assert zf.read("jdoe123/main.py") == b"print('hi')"
        assert json.loads(zf.read("jdoe123/results.json")) == fake_results

        metadata = json.loads(zf.read("jdoe123/metadata.json"))
        assert metadata["submission_id"] == "sub1"
        assert metadata["student_sis_user_id"] == "jdoe123"
        assert metadata["score"] == 95.0
        assert metadata["ai_feedback"] == fake_ai_feedback
        assert metadata["autograder_results"] == fake_results
        assert metadata["submitters"] == [
            {
                "id": "stu1",
                "name": "Jane Doe",
                "email": "jane@example.com",
                "sis_user_id": "jdoe123",
            }
        ]
        assert metadata["test_case_results"] == []


def test_get_all_assignment_submissions_missing_assignment_id(client):
    response = client.get("/get_all_assignment_submissions")

    assert response.status_code == 400
    assert response.get_json()["message"] == "Missing assignment_id"

def test_get_all_assignment_submissions_not_found(client, mocker):
    fake_query = mocker.patch.object(Submission, "query", create=True)
    fake_query.filter_by.return_value.order_by.return_value.all.return_value = []

    response = client.get("/get_all_assignment_submissions?assignment_id=assgn1")

    assert response.status_code == 404
    assert response.get_json()["message"] == "No submissions found for this assignment"

def test_get_all_assignment_submissions_success(client, mocker):
    fake_submissions = [{"id": "sub1", "score": 95}]

    fake_query = mocker.patch.object(Submission, "query", create=True)
    fake_query.filter_by.return_value.order_by.return_value.all.return_value = fake_submissions

    fake_schema = mocker.patch("routes.submission.SubmissionSchema")
    fake_schema.return_value.dump.return_value = fake_submissions

    response = client.get("/get_all_assignment_submissions?assignment_id=assgn1")

    assert response.status_code == 200
    assert response.get_json() == fake_submissions

def test_activate_submission_internal_error(client, mocker):
    payload = {
        "submission_id": "sub1",
        "student_id": "stu1",
        "assignment_id": "assgn1"
    }

    fake_submission = mocker.Mock(student_id="stu1", assignment_id="assgn1", status="graded")
    mock_session = mocker.patch("routes.submission.db.session")
    mock_session.get.return_value = fake_submission
    mock_session.query.side_effect = Exception("database error")

    response = client.post("/activate_submission", json=payload)

    assert response.status_code == 500
    assert response.get_json()["message"] == "Failed to activate submission"
    mock_session.rollback.assert_called_once()

def test_get_submission_details_not_found(client, mocker):
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = None

    response = client.get(
        "/get_submission_details?submission_id=sub1"
    )

    assert response.status_code == 404
    assert response.get_json()["message"] == "No submission found"

def test_get_results_user_not_found(client, mocker):
    mock_query = mocker.patch("routes.submission.db.session.query")

    fake_user_query = mocker.Mock()
    fake_user_query.filter_by.return_value.first.return_value = None
    mock_query.return_value = fake_user_query

    response = client.get("/get_results?email=test@test.com&assignment_id=a1")

    assert response.status_code == 404
    assert response.get_json()["message"] == "User not found"


from io import BytesIO

def test_upload_submission_missing_fields(client):
    response = client.post(
        "/upload_submission",
        data={
            "file": (BytesIO(b"hello"), "test.py")
        },
        content_type="multipart/form-data"
    )

    assert response.status_code == 400
    assert response.get_json()["message"] == "Missing required fields"

def test_upload_submission_assignment_not_found(client, mocker):
    mock_query = mocker.patch(
        "routes.submission.db.session.query"
    )

    mock_query.return_value.filter_by.return_value.first.return_value = None

    response = client.post(
        "/upload_submission",
        data={
            "assignment_id": "a1",
            "student_id": "s1",
            "file": (BytesIO(b"hello"), "test.py")
        },
        content_type="multipart/form-data"
    )

    assert response.status_code == 404

def test_delete_submission_commit_error(client, mocker):
    fake_submission = mocker.Mock(assignment_id="assign-1")
    fake_assignment = mocker.Mock(course_id="course-uuid")

    mocker.patch(
        "routes.submission.db.session.get",
        side_effect=[fake_submission, fake_assignment]
    )
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")

    with client.session_transaction() as sess:
        sess["user_id"] = "instructor-uuid"

    mocker.patch(
        "routes.submission.db.session.delete"
    )

    mocker.patch(
        "routes.submission.db.session.commit",
        side_effect=Exception("db error")
    )

    rollback = mocker.patch(
        "routes.submission.db.session.rollback"
    )

    response = client.delete(
        "/delete_submission?submission_id=123"
    )

    assert response.status_code == 500

    data = response.get_json()
    assert data["message"] == "Failed to delete submission"

    rollback.assert_called_once()


# ---------------------------------------------------------------------------
# Negative-path auth tests (session-based guards)
# ---------------------------------------------------------------------------

def test_delete_submission_unauthenticated(client):
    response = client.delete("/delete_submission?submission_id=123")
    assert response.status_code == 401
    assert "Not authenticated" in response.get_json()["message"]


def test_delete_submission_ta_forbidden(client, mocker):
    fake_submission = mocker.Mock(assignment_id="assign-1")
    fake_assignment = mocker.Mock(course_id="course-uuid")
    mocker.patch("routes.submission.db.session.get", side_effect=[fake_submission, fake_assignment])
    mocker.patch("util.auth.get_user_course_role", return_value="ta")

    with client.session_transaction() as sess:
        sess["user_id"] = "ta-uuid"

    response = client.delete("/delete_submission?submission_id=123")
    assert response.status_code == 403
    assert "Only instructors" in response.get_json()["message"]


def test_upload_assignment_autograder_unauthenticated(client):
    import io
    response = client.post(
        "/upload_assignment_autograder",
        data={"file": (io.BytesIO(b"zip-bytes"), "autograder.zip"), "assignment_id": "assign-1"},
        content_type="multipart/form-data",
    )
    assert response.status_code == 401
    assert "Not authenticated" in response.get_json()["message"]


def test_upload_assignment_autograder_student_forbidden(client, mocker):
    import io
    fake_assignment = mocker.Mock(course_id="course-uuid")
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = fake_assignment
    mocker.patch("util.auth.get_user_course_role", return_value="student")

    with client.session_transaction() as sess:
        sess["user_id"] = "student-uuid"

    response = client.post(
        "/upload_assignment_autograder",
        data={"file": (io.BytesIO(b"zip-bytes"), "autograder.zip"), "assignment_id": "assign-1"},
        content_type="multipart/form-data",
    )
    assert response.status_code == 403
    assert "Only instructors or TAs" in response.get_json()["message"]


# ---------------------------------------------------------------------------
# Direct tests of the real _verify_student_owner logic (bypasses the
# autouse mock via the reference captured at module import time above).
# ---------------------------------------------------------------------------

def test_verify_student_owner_allows_self(app, mocker):
    mock_user = mocker.Mock(id="stu1")
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = mock_user

    with app.test_request_context():
        session["user_id"] = "stu1"
        user = real_verify_student_owner("stu1", "assgn1")

    assert user is mock_user


def test_verify_student_owner_denies_other_student(app, mocker):
    mock_assignment = mocker.Mock(course_id="course-1")
    mock_course = mocker.Mock(instructor_id="instructor-uuid")

    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = mock_assignment
        elif model.__name__ == "Course":
            dummy.filter_by.return_value.first.return_value = mock_course
        elif model.__name__ == "Enrollment":
            dummy.filter_by.return_value.first.return_value = None
        return dummy

    mocker.patch("routes.submission.db.session.query", side_effect=fake_query)

    with app.test_request_context():
        session["user_id"] = "other-student-uuid"
        with pytest.raises(ForbiddenError):
            real_verify_student_owner("stu1", "assgn1")


def test_verify_student_owner_allows_enrolled_instructor(app, mocker):
    mock_assignment = mocker.Mock(course_id="course-1")
    mock_course = mocker.Mock(instructor_id="someone-else")
    mock_enrollment = mocker.Mock(role="instructor")
    mock_target_user = mocker.Mock(id="stu1")

    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = mock_assignment
        elif model.__name__ == "Course":
            dummy.filter_by.return_value.first.return_value = mock_course
        elif model.__name__ == "Enrollment":
            dummy.filter_by.return_value.first.return_value = mock_enrollment
        elif model.__name__ == "User":
            dummy.filter_by.return_value.first.return_value = mock_target_user
        return dummy

    mocker.patch("routes.submission.db.session.query", side_effect=fake_query)

    with app.test_request_context():
        session["user_id"] = "instructor-uuid"
        user = real_verify_student_owner("stu1", "assgn1")

    assert user is mock_target_user


def test_verify_student_owner_allows_enrolled_ta(app, mocker):
    mock_assignment = mocker.Mock(course_id="course-1")
    mock_course = mocker.Mock(instructor_id="someone-else")
    mock_enrollment = mocker.Mock(role="ta")
    mock_target_user = mocker.Mock(id="stu1")

    def fake_query(model):
        dummy = mocker.Mock()
        if model.__name__ == "Assignment":
            dummy.filter_by.return_value.first.return_value = mock_assignment
        elif model.__name__ == "Course":
            dummy.filter_by.return_value.first.return_value = mock_course
        elif model.__name__ == "Enrollment":
            dummy.filter_by.return_value.first.return_value = mock_enrollment
        elif model.__name__ == "User":
            dummy.filter_by.return_value.first.return_value = mock_target_user
        return dummy

    mocker.patch("routes.submission.db.session.query", side_effect=fake_query)

    with app.test_request_context():
        session["user_id"] = "ta-uuid"
        user = real_verify_student_owner("stu1", "assgn1")

    assert user is mock_target_user


# ---------------------------------------------------------------------------
# activate_submission: submission must actually belong to the given
# student_id/assignment_id, not just get a caller-authorization pass.
# ---------------------------------------------------------------------------

def test_activate_submission_wrong_student_forbidden(client, mocker):
    fake_submission = mocker.Mock(student_id="owner-uuid", assignment_id="assgn1")
    mocker.patch("routes.submission.db.session.get", return_value=fake_submission)
    mock_commit = mocker.patch("routes.submission.db.session.commit")

    response = client.post("/activate_submission", json={
        "submission_id": "sub1",
        "student_id": "attacker-uuid",
        "assignment_id": "assgn1",
    })

    assert response.status_code == 403
    assert "does not belong" in response.get_json()["message"]
    mock_commit.assert_not_called()


def test_activate_submission_wrong_assignment_forbidden(client, mocker):
    fake_submission = mocker.Mock(student_id="stu1", assignment_id="other-assgn")
    mocker.patch("routes.submission.db.session.get", return_value=fake_submission)
    mock_commit = mocker.patch("routes.submission.db.session.commit")

    response = client.post("/activate_submission", json={
        "submission_id": "sub1",
        "student_id": "stu1",
        "assignment_id": "assgn1",
    })

    assert response.status_code == 403
    assert "does not belong" in response.get_json()["message"]
    mock_commit.assert_not_called()


def test_activate_submission_not_found(client, mocker):
    mocker.patch("routes.submission.db.session.get", return_value=None)

    response = client.post("/activate_submission", json={
        "submission_id": "missing-sub",
        "student_id": "stu1",
        "assignment_id": "assgn1",
    })

    assert response.status_code == 404
    assert response.get_json()["message"] == "No submission found"


def test_exec_run_with_timeout_raises_distinct_timeout(mocker):
    """A wedged helper exec must not look like a student timeout.

    upload_submission treats subprocess.TimeoutExpired as "the student's program
    ran too long" and records a failed submission for it. Container cleanup and
    the results read share the same subprocess mechanism now, so they raise
    ContainerExecTimeout instead to keep the two cases apart.
    """
    container = mocker.Mock()
    container.name = "assignment_container_test"
    mocker.patch(
        "routes.submission.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="docker exec", timeout=30),
    )

    with pytest.raises(submission_module.ContainerExecTimeout):
        submission_module.exec_run_with_timeout(container, "cat /autograder/results/x.json")


def test_exec_run_with_timeout_merges_stdout_and_stderr(mocker):
    """Callers read .output expecting exec_run(demux=False)'s merged stream."""
    container = mocker.Mock()
    container.name = "assignment_container_test"
    proc = mocker.Mock()
    proc.returncode = 1
    proc.stdout = b"out"
    proc.stderr = b"err"
    mocker.patch("routes.submission.subprocess.run", return_value=proc)

    result = submission_module.exec_run_with_timeout(container, "false")

    assert result.exit_code == 1
    assert result.output == b"outerr"


def test_discard_container_lock_removes_entry():
    """_container_locks must not grow for the lifetime of the process."""
    assignment_id = str(uuid.uuid4())
    submission_module.get_container_lock(assignment_id)
    assert assignment_id in submission_module._container_locks

    submission_module.discard_container_lock(assignment_id)
    assert assignment_id not in submission_module._container_locks

    # Discarding an unknown id is a no-op, not a KeyError.
    submission_module.discard_container_lock(assignment_id)


def test_reset_assignment_container_survives_docker_api_error(app, mocker):
    """A daemon error must not swallow the caller's failed-submission record.

    reset_assignment_container runs while the caller is already handling a
    timeout and still has a Submission row to write. If an APIError escaped
    here, the student would get an opaque 500 and no timeout submission at all.
    """
    assignment = mocker.Mock()
    assignment.id = "assign-id"
    assignment.container_id = "container-abc"

    client_mock = mocker.Mock()
    client_mock.containers.get.side_effect = docker.errors.APIError("daemon busy")
    mocker.patch("routes.submission.get_docker_client", return_value=client_mock)
    mocker.patch("routes.submission.db.session.commit")

    submission_module.reset_assignment_container(assignment)

    assert assignment.container_id is None


def test_archive_staged_files_prunes_empty_scaffolding(app):
    """runs/ should be left holding only in-progress work."""
    assignment_id = str(uuid.uuid4())
    submission_id = str(uuid.uuid4())
    student_id = str(uuid.uuid4())
    routes_dir = os.path.dirname(os.path.abspath(submission_module.__file__))
    assignment_dir = os.path.join(routes_dir, "upload_autograder", "runs", assignment_id)
    submissions_dir = os.path.join(assignment_dir, "submission", submission_id)
    results_dir = os.path.join(assignment_dir, student_id, "results")

    try:
        os.makedirs(submissions_dir)
        os.makedirs(results_dir)
        with open(os.path.join(submissions_dir, "solution.py"), "w") as f:
            f.write("print('hi')")
        results_path = os.path.join(results_dir, "results.json")
        with open(results_path, "w") as f:
            f.write("{}")

        submission_module.archive_staged_files(
            assignment_id, submission_id, submissions_dir, results_path
        )

        assert not os.path.exists(os.path.join(assignment_dir, "submission"))
        assert not os.path.exists(os.path.join(assignment_dir, student_id))
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_archive_staged_files_keeps_parent_with_concurrent_submission(app):
    """Pruning must never disturb another submission still staging."""
    assignment_id = str(uuid.uuid4())
    mine = str(uuid.uuid4())
    theirs = str(uuid.uuid4())
    routes_dir = os.path.dirname(os.path.abspath(submission_module.__file__))
    assignment_dir = os.path.join(routes_dir, "upload_autograder", "runs", assignment_id)
    my_dir = os.path.join(assignment_dir, "submission", mine)
    their_dir = os.path.join(assignment_dir, "submission", theirs)

    try:
        os.makedirs(my_dir)
        os.makedirs(their_dir)
        with open(os.path.join(my_dir, "solution.py"), "w") as f:
            f.write("print('hi')")

        submission_module.archive_staged_files(assignment_id, mine, my_dir)

        assert os.path.isdir(their_dir)
    finally:
        _cleanup_submission_dirs(assignment_id)


# --- Persistent container isolation, staleness and locking -------------------


def _fake_image(mocker, image_id):
    image = mocker.Mock()
    image.id = image_id
    return image


def test_container_image_is_stale_detects_cache_hit_rebuild(app, mocker):
    """A rebuild that Docker served from cache must still be caught.

    The old check compared image *tags*. It only ever worked because a genuine
    rebuild orphans the old tag, leaving container.image.tags empty. When the
    build context is byte-identical Docker returns the cached image, the tag
    never moves, and a tag comparison sees nothing wrong - so students keep
    grading against the container the instructor thought they had replaced.
    Comparing image IDs is what actually answers the question.
    """
    assignment = mocker.Mock()
    assignment.autograder_image_name = "autograder-1"

    container = mocker.Mock()
    container.image = _fake_image(mocker, "sha256:old")

    client_mock = mocker.Mock()
    client_mock.images.get.return_value = _fake_image(mocker, "sha256:new")
    mocker.patch("routes.submission.get_docker_client", return_value=client_mock)

    assert submission_module._container_image_is_stale(container, assignment) is True

    # Same image ID, and the tag still points at it: nothing to do.
    container.image = _fake_image(mocker, "sha256:new")
    assert submission_module._container_image_is_stale(container, assignment) is False


def test_get_or_create_recreates_container_when_image_changed(app, mocker):
    """The riskiest untested path: rebuild the autograder, next run uses it."""
    assignment = mocker.Mock()
    assignment.id = "assign-1"
    assignment.container_id = "container-old"
    assignment.autograder_image_name = "autograder-1"

    stale_container = mocker.Mock()
    stale_container.id = "container-old"
    stale_container.status = "running"
    stale_container.image = _fake_image(mocker, "sha256:old")

    fresh_container = mocker.Mock()
    fresh_container.id = "container-new"
    fresh_container.status = "running"
    fresh_container.image = _fake_image(mocker, "sha256:new")

    client_mock = mocker.Mock()
    client_mock.containers.get.return_value = stale_container
    client_mock.containers.run.return_value = fresh_container
    client_mock.images.get.return_value = _fake_image(mocker, "sha256:new")
    mocker.patch("routes.submission.get_docker_client", return_value=client_mock)
    mocker.patch("routes.submission.db.session.refresh")
    mocker.patch("routes.submission.db.session.expire")
    mocker.patch("routes.submission.exec_run_with_timeout",
                 return_value=submission_module.ExecResult(0, b""))

    engine_conn = mocker.MagicMock()
    engine = mocker.MagicMock()
    engine.begin.return_value.__enter__.return_value = engine_conn
    mocker.patch("routes.submission._get_engine", return_value=engine)

    result = submission_module.get_or_create_assignment_container(assignment)

    stale_container.remove.assert_called_once()
    assert result is fresh_container
    # container_id is persisted on its own connection, not the caller's session.
    assert engine_conn.execute.called


def _get_or_create_mocks(mocker, client_mock):
    mocker.patch("routes.submission.get_docker_client", return_value=client_mock)
    mocker.patch("routes.submission.db.session.refresh")
    mocker.patch("routes.submission.db.session.expire")
    exec_run = mocker.patch("routes.submission.exec_run_with_timeout",
                            return_value=submission_module.ExecResult(0, b""))
    engine_conn = mocker.MagicMock()
    engine = mocker.MagicMock()
    engine.begin.return_value.__enter__.return_value = engine_conn
    mocker.patch("routes.submission._get_engine", return_value=engine)
    return exec_run


def _conflict():
    return docker.errors.APIError("conflict", response=SimpleNamespace(status_code=409))


def _snapshotted(exec_run, container):
    return any(
        c.args[0] is container and submission_module.SOURCE_BASELINE_PATH in c.args[1]
        for c in exec_run.call_args_list
    )


def test_get_or_create_starts_stopped_recorded_container(app, mocker):
    """A daemon restart leaves the recorded container exited; start it before use."""
    assignment = mocker.Mock()
    assignment.id = "assign-1"
    assignment.container_id = "container-existing"
    assignment.autograder_image_name = "autograder-1"

    stopped_container = mocker.Mock()
    stopped_container.id = "container-existing"
    stopped_container.status = "exited"
    stopped_container.image = _fake_image(mocker, "sha256:same")

    def start_it():
        stopped_container.status = "running"

    stopped_container.start.side_effect = start_it

    client_mock = mocker.Mock()
    client_mock.containers.get.return_value = stopped_container
    client_mock.images.get.return_value = _fake_image(mocker, "sha256:same")
    _get_or_create_mocks(mocker, client_mock)

    result = submission_module.get_or_create_assignment_container(assignment)

    stopped_container.start.assert_called_once()
    assert result is stopped_container


def test_get_or_create_replaces_unrecorded_container_on_409(app, mocker):
    """A same-named container we have no record of is removed, not adopted.

    Adopting it skipped the image check and the source snapshot, so a leftover
    from before an autograder re-upload kept grading with the old tests.
    """
    assignment = mocker.Mock()
    assignment.id = "assign-1"
    assignment.container_id = None
    assignment.autograder_image_name = "autograder-1"

    leftover = mocker.Mock()
    leftover.id = "container-leftover"
    fresh = mocker.Mock()
    fresh.id = "container-fresh"
    fresh.status = "running"

    client_mock = mocker.Mock()
    client_mock.containers.run.side_effect = [_conflict(), fresh]
    client_mock.containers.get.return_value = leftover
    exec_run = _get_or_create_mocks(mocker, client_mock)

    result = submission_module.get_or_create_assignment_container(assignment)

    assert result is fresh
    leftover.remove.assert_called_once_with(force=True)
    client_mock.containers.get.assert_called_once_with("assignment_container_assign-1")
    assert _snapshotted(exec_run, fresh)


def test_get_or_create_does_not_reuse_same_named_container_when_recorded_one_is_gone(app, mocker):
    assignment = mocker.Mock()
    assignment.id = "assign-1"
    assignment.container_id = "container-gone"
    assignment.autograder_image_name = "autograder-1"

    leftover = mocker.Mock()
    leftover.id = "container-leftover"
    leftover.status = "running"
    leftover.image = _fake_image(mocker, "sha256:same")
    fresh = mocker.Mock()
    fresh.id = "container-fresh"
    fresh.status = "running"

    def get_by(ref):
        if ref == "assignment_container_assign-1":
            return leftover
        raise docker.errors.NotFound("no such container")

    client_mock = mocker.Mock()
    client_mock.containers.get.side_effect = get_by
    client_mock.containers.run.side_effect = [_conflict(), fresh]
    client_mock.images.get.return_value = _fake_image(mocker, "sha256:same")
    exec_run = _get_or_create_mocks(mocker, client_mock)

    result = submission_module.get_or_create_assignment_container(assignment)

    assert result is fresh
    leftover.remove.assert_called_once_with(force=True)
    assert _snapshotted(exec_run, fresh)


def test_get_or_create_fails_when_409_persists_after_removal(app, mocker):
    assignment = mocker.Mock()
    assignment.id = "assign-1"
    assignment.container_id = None
    assignment.autograder_image_name = "autograder-1"

    client_mock = mocker.Mock()
    client_mock.containers.run.side_effect = [_conflict(), _conflict()]
    client_mock.containers.get.return_value = mocker.Mock()
    _get_or_create_mocks(mocker, client_mock)

    with pytest.raises(InternalProcessingError):
        submission_module.get_or_create_assignment_container(assignment)
    assert client_mock.containers.run.call_count == 2


def test_get_or_create_fails_when_leftover_cannot_be_removed(app, mocker):
    assignment = mocker.Mock()
    assignment.id = "assign-1"
    assignment.container_id = None
    assignment.autograder_image_name = "autograder-1"

    leftover = mocker.Mock()
    leftover.remove.side_effect = docker.errors.APIError("removal in progress")

    client_mock = mocker.Mock()
    client_mock.containers.run.side_effect = [_conflict(), mocker.Mock()]
    client_mock.containers.get.return_value = leftover
    _get_or_create_mocks(mocker, client_mock)

    with pytest.raises(InternalProcessingError):
        submission_module.get_or_create_assignment_container(assignment)
    assert client_mock.containers.run.call_count == 1


def test_source_baseline_snapshot_is_idempotent(app, mocker):
    """Never re-snapshot: the baseline must come from the pristine image only."""
    container = mocker.Mock()
    assignment = mocker.Mock()
    assignment.id = "assign-1"
    exec_mock = mocker.patch(
        "routes.submission.exec_run_with_timeout",
        return_value=submission_module.ExecResult(0, b""),
    )

    submission_module._snapshot_autograder_source(container, assignment)

    script = exec_mock.call_args[0][1]
    assert script.startswith(f"test -d {submission_module.SOURCE_BASELINE_PATH} ||")
    assert f"chmod 700 {submission_module.SOURCE_BASELINE_PATH}" in script


def test_advisory_lock_key_is_stable_across_processes():
    """hash() is randomised per process; the lock key must not be.

    Two gunicorn workers deriving different keys for the same assignment would
    take different advisory locks and grade concurrently in one container,
    which is the whole failure this lock exists to prevent.
    """
    assignment_id = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"
    key = submission_module._advisory_lock_key(assignment_id)

    assert key == submission_module._advisory_lock_key(assignment_id)
    assert key != submission_module._advisory_lock_key(str(uuid.uuid4()))
    # Must fit Postgres bigint.
    assert -(2 ** 63) <= key < 2 ** 63


def test_assignment_container_lock_takes_and_releases_advisory_lock(app, mocker):
    """On Postgres the lock has to span processes, not just threads."""
    conn = mocker.MagicMock()
    engine = mocker.MagicMock()
    engine.dialect.name = "postgresql"
    engine.connect.return_value = conn
    mocker.patch("routes.submission._get_engine", return_value=engine)

    assignment_id = str(uuid.uuid4())
    with submission_module.assignment_container_lock(assignment_id):
        pass

    statements = [call.args[0] for call in conn.exec_driver_sql.call_args_list]
    assert any("pg_advisory_lock" in s for s in statements)
    assert any("pg_advisory_unlock" in s for s in statements)
    conn.close.assert_called_once()


def test_assignment_container_lock_releases_on_exception(app, mocker):
    """A failed grading run must not leave the advisory lock held."""
    conn = mocker.MagicMock()
    engine = mocker.MagicMock()
    engine.dialect.name = "postgresql"
    engine.connect.return_value = conn
    mocker.patch("routes.submission._get_engine", return_value=engine)

    with pytest.raises(RuntimeError):
        with submission_module.assignment_container_lock(str(uuid.uuid4())):
            raise RuntimeError("autograder exploded")

    statements = [call.args[0] for call in conn.exec_driver_sql.call_args_list]
    assert any("pg_advisory_unlock" in s for s in statements)
    conn.close.assert_called_once()


def test_assignment_container_lock_skips_advisory_on_sqlite(app, mocker):
    """sqlite has no advisory locks; the in-process lock stands alone there."""
    engine = mocker.MagicMock()
    engine.dialect.name = "sqlite"
    mocker.patch("routes.submission._get_engine", return_value=engine)

    with submission_module.assignment_container_lock(str(uuid.uuid4())):
        pass

    engine.connect.assert_not_called()


def test_reset_assignment_container_survives_commit_failure(app, mocker):
    """The docstring promises this never raises - including from its finally.

    On a timeout the caller runs this and then records the student's failed
    submission. A commit error escaping here replaced that record with a bare
    500 and lost the row entirely, which is the outcome the swallow-and-log
    contract exists to prevent.
    """
    assignment = mocker.Mock()
    assignment.id = "assign-id"
    assignment.container_id = "container-abc"

    client_mock = mocker.Mock()
    client_mock.containers.get.return_value = mocker.Mock()
    mocker.patch("routes.submission.get_docker_client", return_value=client_mock)
    mocker.patch("routes.submission.db.session.commit",
                 side_effect=Exception("database is gone"))
    rollback = mocker.patch("routes.submission.db.session.rollback")

    submission_module.reset_assignment_container(assignment)

    assert assignment.container_id is None
    rollback.assert_called_once()


def _real_assignment(**overrides):
    assignment = Assignment(
        id=str(uuid.uuid4()),
        name="A1",
        course_id=str(uuid.uuid4()),
        allow_file_upload=True,
        published=True,
        autograder_image_name="autograder-test",
        autograder_timeout=30,
        **overrides,
    )
    db.session.add(assignment)
    db.session.commit()
    return assignment.id


def _lock_spy(mocker):
    seen = []

    @submission_module.contextmanager
    def fake_lock(lock_id):
        seen.append((lock_id, db.session().in_transaction()))
        raise InternalProcessingError("stop after lock")
        yield

    mocker.patch("routes.submission.assignment_container_lock", side_effect=fake_lock)
    return seen


def test_upload_autograder_releases_db_connection_before_waiting_for_lock(client, mocker):
    assignment_id = _real_assignment()
    mocker.patch("routes.submission.require_authenticated")
    mocker.patch("routes.submission.require_course_role")
    mocker.patch("routes.submission.get_docker_client")
    seen = _lock_spy(mocker)

    try:
        response = client.post(
            "/upload_assignment_autograder",
            data={
                "assignment_id": assignment_id,
                "autograder_timeout": "30",
                "file": (io.BytesIO(b"zip-bytes"), "autograder.zip"),
            },
            content_type="multipart/form-data",
        )

        assert response.status_code == 500
        assert seen == [(assignment_id, False)]
    finally:
        _cleanup_submission_dirs(assignment_id)


def _grade_script_lines():
    return [line.strip() for line in submission_module._GRADE_SCRIPT.splitlines() if line.strip()]


def _line_index(lines, fragment):
    matches = [i for i, line in enumerate(lines) if fragment in line]
    assert len(matches) == 1, (fragment, matches)
    return matches[0]


def test_grade_script_resets_workspace_before_the_submission_arrives(app):
    """Reset must finish before the submission is unpacked."""
    lines = _grade_script_lines()
    unpack = _line_index(lines, "tar -x")
    reset_steps = [
        submission_module._KILL_SANDBOX_PROCESSES,
        "find / /dev/shm -xdev -depth -user 65534 -not -path '/autograder/*' -delete",
        "rm -rf /autograder/source",
        f"cp -a {submission_module.SOURCE_BASELINE_PATH} /autograder/source",
        "find /autograder/submission /autograder/results -mindepth 1 -delete",
        "chown -R 65534:65534 /autograder/source /autograder/submission /autograder/results",
    ]
    positions = [lines.index(next(l for l in lines if l.startswith(step))) for step in reset_steps]
    assert positions == sorted(positions)
    assert positions[-1] < unpack
    for step in reset_steps[1:]:
        line = next(l for l in lines if l.startswith(step))
        assert line.endswith(f"|| exit {submission_module.GRADE_EXIT_RESET_FAILED}")


def test_grade_script_gives_unpacked_submission_to_autograder_user(app):
    """tar runs as root; without this the autograder can't edit submitted files."""
    lines = _grade_script_lines()
    unpack = _line_index(lines, "tar -x")
    chown = _line_index(lines, "chown -R 65534:65534 /autograder/submission >&2")
    run = _line_index(lines, "/autograder/source/run_autograder")
    assert unpack < chown < run
    assert lines[chown].endswith(f"|| exit {submission_module.GRADE_EXIT_COPY_FAILED}")


def test_grade_script_runs_autograder_as_unprivileged_user_under_time_limit(app):
    """Running as root let a submission edit the saved grader copy and installed packages."""
    lines = _grade_script_lines()
    run = lines[_line_index(lines, "/autograder/source/run_autograder")]
    run_cmd = run + " " + lines[_line_index(lines, "/autograder/source/run_autograder") - 1]

    assert "HOME=/tmp" in run_cmd
    assert 'timeout -s KILL "$1"' in run_cmd
    assert "setpriv --reuid=65534 --regid=65534 --clear-groups" in run_cmd
    # Besides the student's run, only the process cleanup drops to the sandbox
    # user; nothing else in the script runs as nobody.
    allowed = {run, submission_module._KILL_SANDBOX_PROCESSES}
    setpriv_lines = [line for line in lines if "setpriv" in line]
    assert set(setpriv_lines) <= allowed, setpriv_lines


def test_grade_script_keeps_student_output_off_stdout_and_private(app):
    """stdout only has results.json and the run log is root only."""
    lines = _grade_script_lines()
    log = submission_module.AUTOGRADER_LOG_PATH
    lock_down = _line_index(lines, f"chmod 600 {log}")
    run = _line_index(lines, "/autograder/source/run_autograder")

    assert lock_down < run
    assert f">{log} 2>&1" in lines[run]
    assert f"cat {log} >&2" in lines
    assert lines[-1] == (
        f"cat /autograder/results/results.json || exit {submission_module.GRADE_EXIT_NO_RESULTS}"
    )


def test_grade_script_refuses_a_symlinked_results_file(app):
    """results.json is read as root, so a symlink could print a hidden test."""
    lines = _grade_script_lines()
    leftover_kill = max(i for i, line in enumerate(lines) if line == submission_module._KILL_SANDBOX_PROCESSES)
    check = _line_index(lines, "[ ! -L /autograder/results/results.json ]")
    read = _line_index(lines, "cat /autograder/results/results.json")

    assert leftover_kill < check < read
    assert "[ -f /autograder/results/results.json ]" in lines[check]
    assert lines[check].endswith(f"|| exit {submission_module.GRADE_EXIT_NO_RESULTS}")


def test_grade_script_reports_timeout_only_after_the_limit(app):
    """A SIGKILL before the limit (e.g. out of memory) is a crash, not a timeout."""
    lines = _grade_script_lines()
    start = _line_index(lines, "start=$(date +%s)")
    run = _line_index(lines, "/autograder/source/run_autograder")
    timed_out = _line_index(lines, '"$rc" -eq 137')

    assert start < run < timed_out
    assert '$(( $(date +%s) - start )) -ge "$1"' in lines[timed_out]


def test_grade_script_kills_leftover_student_processes_before_reading_results(app):
    """Kill leftover student processes before reading results (python:3.9-slim has no /usr/bin/kill)."""
    lines = _grade_script_lines()
    run = _line_index(lines, "/autograder/source/run_autograder")
    read = _line_index(lines, "cat /autograder/results/results.json")
    kills = [i for i, line in enumerate(lines) if line == submission_module._KILL_SANDBOX_PROCESSES]

    assert kills[0] == 0
    assert any(run < i < read for i in kills)


def test_run_grading_sends_submission_on_stdin_in_one_root_exec(app, mocker, tmp_path):
    submission_file = tmp_path / "solution.py"
    submission_file.write_bytes(b"print('hello')")
    container = mocker.Mock()
    container.name = "assignment_container_test"
    run = mocker.patch(
        "routes.submission.subprocess.run",
        return_value=SimpleNamespace(returncode=0, stdout=b"{}", stderr=b""),
    )

    submission_module.run_grading(container, str(submission_file), "solution.py", 30)

    run.assert_called_once()
    args = run.call_args.args[0]
    assert args[:4] == ["docker", "exec", "-i", "assignment_container_test"]
    assert "-u" not in args
    assert args[4:7] == ["sh", "-c", submission_module._GRADE_SCRIPT]
    # timeout is passed as $1, not formatted into the script
    assert args[7:] == ["grade", "30"]
    assert run.call_args.kwargs["timeout"] == 30 + submission_module.GRADE_OVERHEAD_TIMEOUT

    with tarfile.open(
        fileobj=io.BytesIO(run.call_args.kwargs["input"])
    ) as tar:
        assert tar.getnames() == ["solution.py"]
        assert tar.extractfile("solution.py").read() == b"print('hello')"


def test_run_grading_reports_a_hung_exec_as_container_timeout(app, mocker, tmp_path):
    """Outer timeout means the container is stuck."""
    submission_file = tmp_path / "solution.py"
    submission_file.write_bytes(b"print('hello')")
    container = mocker.Mock()
    container.name = "assignment_container_test"
    mocker.patch(
        "routes.submission.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="docker exec", timeout=90),
    )

    with pytest.raises(submission_module.ContainerExecTimeout):
        submission_module.run_grading(container, str(submission_file), "solution.py", 30)


def _post_submission(client, assignment_id, student_id):
    return client.post(
        "/upload_submission",
        data={
            "assignment_id": assignment_id,
            "student_id": student_id,
            "file": (io.BytesIO(b"print('hello')"), "solution.py"),
        },
    )


@pytest.mark.parametrize("timeout_value", ["0", "-5", "abc", "2.5"])
def test_upload_autograder_rejects_invalid_timeout(client, mocker, timeout_value):
    assignment_id = _real_assignment()
    mocker.patch("routes.submission.require_authenticated")
    mocker.patch("routes.submission.require_course_role")
    docker_client = mocker.patch("routes.submission.get_docker_client")

    try:
        response = client.post(
            "/upload_assignment_autograder",
            data={
                "assignment_id": assignment_id,
                "autograder_timeout": timeout_value,
                "file": (io.BytesIO(b"zip-bytes"), "autograder.zip"),
            },
            content_type="multipart/form-data",
        )

        assert response.status_code == 400
        assert db.session.get(Assignment, assignment_id).autograder_timeout == 30
        docker_client.assert_not_called()
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_queues_pending_row_and_returns_202(client, mocker):
    assignment_id = _real_assignment()
    student_id = str(uuid.uuid4())
    import routes.grading_tasks as grading_tasks
    delay = mocker.patch.object(grading_tasks.grade_submission, "delay")

    try:
        response = _post_submission(client, assignment_id, student_id)

        assert response.status_code == 202
        body = response.get_json()
        assert body["status"] == "pending"
        submission_id = body["submissionID"]

        sub = db.session.get(Submission, submission_id)
        assert sub.status == "pending"
        assert sub.active is False
        assert sub.completed is False
        assert sub.submission_number == 1
        delay.assert_called_once_with(submission_id)
        staged = os.path.join(submission_module.staging_dir(assignment_id, submission_id), "solution.py")
        assert os.path.isfile(staged)
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_numbers_submissions_sequentially(client, mocker):
    assignment_id = _real_assignment()
    student_id = str(uuid.uuid4())
    import routes.grading_tasks as grading_tasks
    mocker.patch.object(grading_tasks.grade_submission, "delay")

    try:
        first = _post_submission(client, assignment_id, student_id).get_json()["submissionID"]
        second = _post_submission(client, assignment_id, student_id).get_json()["submissionID"]

        assert db.session.get(Submission, first).submission_number == 1
        assert db.session.get(Submission, second).submission_number == 2
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_keeps_previous_active_submission(client, mocker):
    assignment_id = _real_assignment()
    student_id = str(uuid.uuid4())
    previous = Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=student_id,
        assignment_id=assignment_id, student_code_file=b"old", score=18,
        execution_time=0.0, submitted_at=datetime.now() - timedelta(hours=1),
        active=True, completed=True, status="graded", submission_number=1,
    )
    db.session.add(previous)
    db.session.commit()
    previous_id = previous.id
    import routes.grading_tasks as grading_tasks
    mocker.patch.object(grading_tasks.grade_submission, "delay")

    try:
        response = _post_submission(client, assignment_id, student_id)

        assert response.status_code == 202
        db.session.expire_all()
        assert db.session.get(Submission, previous_id).active is True
        assert db.session.get(Submission, response.get_json()["submissionID"]).submission_number == 2
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_removes_row_when_enqueue_fails(client, mocker):
    assignment_id = _real_assignment()
    student_id = str(uuid.uuid4())
    import routes.grading_tasks as grading_tasks
    mocker.patch.object(grading_tasks.grade_submission, "delay", side_effect=ConnectionError("redis down"))

    try:
        response = _post_submission(client, assignment_id, student_id)

        assert response.status_code == 500
        assert "temporarily unavailable" in response.get_json()["message"]
        assert Submission.query.filter_by(student_id=student_id).count() == 0
        staging_root = os.path.join(
            os.path.dirname(os.path.abspath(submission_module.__file__)),
            "upload_autograder", "runs", assignment_id, "submission",
        )
        assert not os.path.isdir(staging_root) or os.listdir(staging_root) == []
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_logs_upload_timings(client, mocker, caplog):
    caplog.set_level("INFO", logger="routes.submission")
    assignment_id = _real_assignment()
    student_id = str(uuid.uuid4())
    import routes.grading_tasks as grading_tasks
    mocker.patch.object(grading_tasks.grade_submission, "delay")

    try:
        response = _post_submission(client, assignment_id, student_id)

        assert response.status_code == 202
        logged = [r.getMessage() for r in caplog.records if r.getMessage().startswith("upload_timing")]
        assert len(logged) == 1
        timings = json.loads(logged[0].split(" ", 3)[3])
        assert set(timings) == {"validate", "stage", "record", "enqueue", "total"}
    finally:
        _cleanup_submission_dirs(assignment_id)


def _login(client, user_id=None):
    with client.session_transaction() as sess:
        sess["user_id"] = user_id or str(uuid.uuid4())


def test_get_submission_status_missing_id(client):
    _login(client)
    response = client.get("/get_submission_status")
    assert response.status_code == 400


def test_get_submission_status_not_found(app, client):
    _login(client)
    response = client.get(f"/get_submission_status?submission_id={uuid.uuid4()}")
    assert response.status_code == 404


def test_get_submission_status_checks_login_before_lookup(app, client):
    # A logged-out caller gets 401 whether or not the id exists.
    response = client.get(f"/get_submission_status?submission_id={uuid.uuid4()}")
    assert response.status_code == 401


def test_get_submission_status_rejects_malformed_id(app, client):
    _login(client)
    response = client.get("/get_submission_status?submission_id=not-a-uuid")
    assert response.status_code == 400


def test_get_submission_status_returns_status_without_score(app, client):
    sub = Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=str(uuid.uuid4()),
        assignment_id=str(uuid.uuid4()), student_code_file=b"code", score=7,
        execution_time=0.0, submitted_at=datetime.now(), active=False,
        completed=False, status="running", submission_number=1,
    )
    db.session.add(sub)
    db.session.commit()
    with client.session_transaction() as sess:
        sess["user_id"] = sub.student_id

    response = client.get(f"/get_submission_status?submission_id={sub.id}")

    assert response.status_code == 200
    assert response.get_json() == {"submissionID": sub.id, "status": "running"}


@pytest.mark.parametrize("status", ["pending", "running"])
def test_rerun_submission_autograder_rejects_submission_still_grading(client, mocker, status):
    existing_submission, _ = _mock_rerun_submission_and_assignment(
        mocker, student_id="student-uuid", autograder_image_name="autograder-test"
    )
    existing_submission.status = status

    with client.session_transaction() as sess:
        sess["user_id"] = "student-uuid"

    response = client.post("/rerun_submission_autograder", json={"submission_id": "sub1"})

    assert response.status_code == 409
    assert "still being graded" in response.get_json()["message"]


@pytest.mark.parametrize("status", ["pending", "running", "failed"])
def test_activate_submission_rejects_ungraded_submission(client, mocker, status):
    payload = {"submission_id": "sub1", "student_id": "stu1", "assignment_id": "assgn1"}
    fake_submission = mocker.Mock(student_id="stu1", assignment_id="assgn1", status=status)
    mocker.patch("routes.submission.db.session.get", return_value=fake_submission)
    mock_commit = mocker.patch("routes.submission.db.session.commit")

    response = client.post("/activate_submission", json=payload)

    assert response.status_code == 409
    mock_commit.assert_not_called()


def _graded_row(assignment_id, student_id, submitted_at, active=False):
    sub = Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=student_id,
        assignment_id=assignment_id, student_code_file=b"code", score=1,
        execution_time=0.0, submitted_at=submitted_at, active=active,
        completed=True, status="graded", submission_number=1,
    )
    db.session.add(sub)
    db.session.commit()
    return sub.id


def test_activate_if_newest_activates_when_nothing_active(app):
    assignment_id, student_id = str(uuid.uuid4()), str(uuid.uuid4())
    sub_id = _graded_row(assignment_id, student_id, datetime.now())

    assert submission_module.activate_if_newest(db.session.get(Submission, sub_id)) is True
    db.session.commit()

    assert db.session.get(Submission, sub_id).active is True


def test_activate_if_newest_replaces_older_active_submission(app):
    assignment_id, student_id = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime.now()
    older_id = _graded_row(assignment_id, student_id, now - timedelta(minutes=5), active=True)
    newer_id = _graded_row(assignment_id, student_id, now)

    assert submission_module.activate_if_newest(db.session.get(Submission, newer_id)) is True
    db.session.commit()
    db.session.expire_all()

    assert db.session.get(Submission, newer_id).active is True
    assert db.session.get(Submission, older_id).active is False


def test_activate_if_newest_leaves_older_submission_inactive_when_newer_already_active(app):
    assignment_id, student_id = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime.now()
    newer_id = _graded_row(assignment_id, student_id, now, active=True)
    older_id = _graded_row(assignment_id, student_id, now - timedelta(minutes=1))

    assert submission_module.activate_if_newest(db.session.get(Submission, older_id)) is False
    db.session.commit()
    db.session.expire_all()

    assert db.session.get(Submission, newer_id).active is True
    assert db.session.get(Submission, older_id).active is False


def test_activate_if_newest_clears_every_stale_active_row(app):
    assignment_id, student_id = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime.now()
    stale_ids = [
        _graded_row(assignment_id, student_id, now - timedelta(minutes=10), active=True),
        _graded_row(assignment_id, student_id, now - timedelta(minutes=5), active=True),
    ]
    newest_id = _graded_row(assignment_id, student_id, now)

    submission_module.activate_if_newest(db.session.get(Submission, newest_id))
    db.session.commit()
    db.session.expire_all()

    assert [db.session.get(Submission, i).active for i in stale_ids] == [False, False]
    assert db.session.get(Submission, newest_id).active is True


def test_activate_if_newest_ignores_other_students(app):
    assignment_id = str(uuid.uuid4())
    now = datetime.now()
    other_id = _graded_row(assignment_id, str(uuid.uuid4()), now + timedelta(minutes=1), active=True)
    mine_id = _graded_row(assignment_id, str(uuid.uuid4()), now)

    assert submission_module.activate_if_newest(db.session.get(Submission, mine_id)) is True
    db.session.commit()
    db.session.expire_all()

    assert db.session.get(Submission, other_id).active is True


def test_lock_student_submissions_skips_advisory_lock_on_sqlite(app, mocker):
    execute = mocker.patch("routes.submission.db.session.execute")

    submission_module.lock_student_submissions("student", "assignment")

    execute.assert_not_called()


def test_lock_student_submissions_takes_transaction_lock_on_postgres(app, mocker):
    engine = mocker.Mock()
    engine.dialect.name = "postgresql"
    mocker.patch("routes.submission._get_engine", return_value=engine)
    execute = mocker.patch("routes.submission.db.session.execute")

    submission_module.lock_student_submissions("student", "assignment")

    statement, params = execute.call_args.args
    assert "pg_advisory_xact_lock" in str(statement)
    assert params == {"key": submission_module._advisory_lock_key("student:assignment")}


def _open_upload_assignment(mocker, submission_files):
    fake_assignment = mocker.Mock()
    fake_assignment.allow_file_upload = True
    fake_assignment.published = True
    fake_assignment.published_date = None
    fake_assignment.due_date = None
    fake_assignment.late_due_date = None
    fake_assignment.late_submission = False
    fake_assignment.autograder_image_name = ""
    fake_assignment.submission_files = submission_files
    return fake_assignment


def test_upload_submission_renames_to_required_file_name(client, mocker):
    assignment_id = str(uuid.uuid4())
    student_id = str(uuid.uuid4())
    _mock_assignment_lookups(mocker, _open_upload_assignment(mocker, ["calculator.py"]))

    try:
        response = client.post(
            "/upload_submission",
            data={
                "assignment_id": assignment_id,
                "student_id": student_id,
                "file": (io.BytesIO(b"print('hello')"), "My Calc.PY"),
            },
        )

        assert response.status_code == 200
        submission_id = response.get_json()["submissionID"]
        archived_path = submission_module.archive_dir(assignment_id, submission_id)
        assert set(os.listdir(archived_path)) == {"calculator.py"}
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_rejects_wrong_extension_for_required_file(client, mocker):
    assignment_id = str(uuid.uuid4())
    _mock_assignment_lookups(mocker, _open_upload_assignment(mocker, ["calculator.py"]))
    stage = mocker.patch("routes.submission.stage_submission")

    response = client.post(
        "/upload_submission",
        data={
            "assignment_id": assignment_id,
            "student_id": str(uuid.uuid4()),
            "file": (io.BytesIO(b"hello"), "calculator.txt"),
        },
    )

    assert response.status_code == 400
    assert response.get_json()["message"] == "This assignment requires a file named calculator.py"
    stage.assert_not_called()


def test_upload_submission_keeps_name_with_several_required_files(client, mocker):
    assignment_id = str(uuid.uuid4())
    _mock_assignment_lookups(mocker, _open_upload_assignment(mocker, ["Main.java", "Helper.java"]))

    try:
        response = client.post(
            "/upload_submission",
            data={
                "assignment_id": assignment_id,
                "student_id": str(uuid.uuid4()),
                "file": (io.BytesIO(b"PK"), "submission.zip"),
            },
        )

        assert response.status_code == 200
        submission_id = response.get_json()["submissionID"]
        archived_path = submission_module.archive_dir(assignment_id, submission_id)
        assert set(os.listdir(archived_path)) == {"submission.zip"}
    finally:
        _cleanup_submission_dirs(assignment_id)


def _status_row(student_id=None):
    assignment_id = _real_assignment()
    sub = Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=student_id or str(uuid.uuid4()),
        assignment_id=assignment_id, student_code_file=b"code", execution_time=0.0,
        submitted_at=datetime.now(timezone.utc), active=False, completed=False,
        status="pending", submission_number=1,
    )
    db.session.add(sub)
    db.session.commit()
    return sub.id


def test_get_submission_status_requires_login(app, client):
    sub_id = _status_row()

    response = client.get(f"/get_submission_status?submission_id={sub_id}")

    assert response.status_code == 401


def test_get_submission_status_forbids_other_students(app, client):
    sub_id = _status_row()
    with client.session_transaction() as sess:
        sess["user_id"] = str(uuid.uuid4())

    response = client.get(f"/get_submission_status?submission_id={sub_id}")

    assert response.status_code == 403


def test_get_submission_status_allows_course_staff(app, client, mocker):
    sub_id = _status_row()
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")
    with client.session_transaction() as sess:
        sess["user_id"] = str(uuid.uuid4())

    response = client.get(f"/get_submission_status?submission_id={sub_id}")

    assert response.status_code == 200
    assert response.get_json()["status"] == "pending"


def test_get_latest_submission_skips_ungraded_rows(app, client):
    assignment_id, student_id = _real_assignment(), str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    graded_id = _graded_row(assignment_id, student_id, now - timedelta(minutes=5))
    db.session.add(Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=student_id,
        assignment_id=assignment_id, student_code_file=b"code", execution_time=0.0,
        submitted_at=now, active=False, completed=False, status="pending", submission_number=2,
    ))
    db.session.commit()

    response = client.get(f"/get_latest_submission?student_id={student_id}&assignment_id={assignment_id}")

    assert response.status_code == 200
    assert response.get_json()["id"] == graded_id


def test_get_results_skips_pending_and_failed_rows(app, client):
    assignment_id, student_id = _real_assignment(), str(uuid.uuid4())
    db.session.add(User(id=student_id, name="S", email_address=f"{student_id}@x.com",
                        password="x", sis_user_id=student_id, role="student"))
    db.session.commit()
    now = datetime.now(timezone.utc)
    graded_id = _graded_row(assignment_id, student_id, now - timedelta(hours=2))
    _failed_row(assignment_id, student_id, now - timedelta(hours=1))
    db.session.add(Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=student_id,
        assignment_id=assignment_id, student_code_file=b"code", execution_time=0.0,
        submitted_at=now, active=False, completed=False, status="pending", submission_number=3,
    ))
    db.session.commit()
    _login(client, student_id)

    response = client.get(f"/get_results?email={student_id}@x.com&assignment_id={assignment_id}")

    assert response.status_code == 200
    assert [row["id"] for row in response.get_json()] == [graded_id]


def test_get_latest_submission_with_only_pending_rows_finds_nothing(app, client):
    assignment_id, student_id = _real_assignment(), str(uuid.uuid4())
    db.session.add(Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=student_id,
        assignment_id=assignment_id, student_code_file=b"code", execution_time=0.0,
        submitted_at=datetime.now(timezone.utc), active=False, completed=False,
        status="pending", submission_number=1,
    ))
    db.session.commit()

    response = client.get(f"/get_latest_submission?student_id={student_id}&assignment_id={assignment_id}")

    assert response.get_json()["message"] == "No submissions found"


def test_upload_submission_timestamps_pending_row_in_utc(client, mocker):
    assignment_id = _real_assignment()
    import routes.grading_tasks as grading_tasks
    mocker.patch.object(grading_tasks.grade_submission, "delay")
    seen = _capture_submitted_at(mocker)

    try:
        response = _post_submission(client, assignment_id, str(uuid.uuid4()))

        assert response.status_code == 202
        assert seen[-1].tzinfo is not None
    finally:
        _cleanup_submission_dirs(assignment_id)


def _capture_submitted_at(mocker):
    seen = []
    real_add = db.session.add

    def capture(obj):
        if isinstance(obj, Submission):
            seen.append(obj.submitted_at)
        return real_add(obj)

    mocker.patch("routes.submission.db.session.add", side_effect=capture)
    return seen


def test_upload_submission_without_autograder_takes_student_lock(client, mocker):
    assignment_id = str(uuid.uuid4())
    student_id = str(uuid.uuid4())
    _mock_assignment_lookups(mocker, _open_upload_assignment(mocker, None))
    lock = mocker.patch("routes.submission.lock_student_submissions")

    try:
        response = _post_submission(client, assignment_id, student_id)

        assert response.status_code == 200
        lock.assert_called_once_with(student_id, assignment_id)
        saved = submission_module.db.session.add.call_args.args[0]
        assert saved.submitted_at.tzinfo is not None
    finally:
        _cleanup_submission_dirs(assignment_id)


def _rerun_setup(mocker, student_id, stdout=b'{"score": 9}', timeout=False):
    container = mocker.Mock()
    container.exec_run.return_value = SimpleNamespace(exit_code=0, output=stdout)
    docker_client = mocker.Mock()
    docker_client.containers.run.return_value = container
    mocker.patch("routes.submission.get_docker_client", return_value=docker_client)
    if timeout:
        mocker.patch("routes.submission.subprocess.run",
                     side_effect=subprocess.TimeoutExpired(cmd="docker exec", timeout=30))
    else:
        mocker.patch("routes.submission.subprocess.run",
                     return_value=SimpleNamespace(returncode=0, stdout=b"", stderr=b""))


def _rerun(client, student_id, submission_id):
    with client.session_transaction() as sess:
        sess["user_id"] = student_id
    return client.post("/rerun_submission_autograder", json={"submission_id": submission_id})


def _failed_row(assignment_id, student_id, submitted_at):
    sub = Submission(
        id=str(uuid.uuid4()), file_name="solution.py", student_id=student_id,
        assignment_id=assignment_id, student_code_file=b"print('hi')", execution_time=0.0,
        submitted_at=submitted_at, active=False, completed=False, status="failed",
        submission_number=1,
    )
    db.session.add(sub)
    db.session.commit()
    return sub.id


def test_rerun_of_failed_submission_marks_it_graded_and_active(client, mocker):
    assignment_id, student_id = _real_assignment(), str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    previous_id = _graded_row(assignment_id, student_id, now - timedelta(hours=1), active=True)
    failed_id = _failed_row(assignment_id, student_id, now)
    _rerun_setup(mocker, student_id)

    try:
        response = _rerun(client, student_id, failed_id)

        assert response.status_code == 200
        db.session.expire_all()
        rerun = db.session.get(Submission, failed_id)
        assert rerun.status == "graded"
        assert rerun.completed is True
        assert rerun.score == 9
        assert rerun.active is True
        assert db.session.get(Submission, previous_id).active is False
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_rerun_of_older_failed_submission_keeps_newer_one_active(client, mocker):
    assignment_id, student_id = _real_assignment(), str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    newer_id = _graded_row(assignment_id, student_id, now, active=True)
    failed_id = _failed_row(assignment_id, student_id, now - timedelta(hours=1))
    _rerun_setup(mocker, student_id)

    try:
        response = _rerun(client, student_id, failed_id)

        assert response.status_code == 200
        db.session.expire_all()
        assert db.session.get(Submission, failed_id).status == "graded"
        assert db.session.get(Submission, failed_id).active is False
        assert db.session.get(Submission, newer_id).active is True
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_rerun_timeout_of_failed_submission_makes_it_active(client, mocker):
    assignment_id, student_id = _real_assignment(), str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    previous_id = _graded_row(assignment_id, student_id, now - timedelta(hours=1), active=True)
    failed_id = _failed_row(assignment_id, student_id, now)
    _rerun_setup(mocker, student_id, timeout=True)

    try:
        response = _rerun(client, student_id, failed_id)

        assert response.status_code == 504
        db.session.expire_all()
        assert db.session.get(Submission, failed_id).active is True
        assert db.session.get(Submission, previous_id).active is False
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_rerun_timeout_records_graded_timeout_payload(client, mocker):
    assignment_id, student_id = _real_assignment(), str(uuid.uuid4())
    failed_id = _failed_row(assignment_id, student_id, datetime.now(timezone.utc))
    _rerun_setup(mocker, student_id, timeout=True)

    try:
        response = _rerun(client, student_id, failed_id)

        assert response.status_code == 504
        db.session.expire_all()
        rerun = db.session.get(Submission, failed_id)
        assert rerun.status == "graded"
        assert rerun.score == 0
        assert json.loads(rerun.results) == submission_module._timeout_payload(30)
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_grade_script_kills_only_sandbox_user_processes(app):
    """`kill -9 -1` as root would also kill the container's main process, and
    with Docker's init as PID 1 that stops the container mid-exec. The cleanup
    runs as the sandbox user, through the shell builtin (python:3.9-slim has no
    /usr/bin/kill)."""
    kill = submission_module._KILL_SANDBOX_PROCESSES
    assert kill.startswith("setpriv --reuid=65534 --regid=65534 --clear-groups ")
    assert "sh -c 'kill -9 -1'" in kill
    lines = _grade_script_lines()
    assert "kill -9 -1 2>/dev/null" not in lines
    assert sum(line == kill for line in lines) == 2


def _capture_dockerfile(mocker):
    """Patch the Docker client so images.build records the Dockerfile, then fails the build."""
    captured = {}

    def fake_build(path, tag):
        with open(os.path.join(path, "Dockerfile")) as f:
            captured["dockerfile"] = f.read()
        raise docker.errors.BuildError("stop after capture", build_log=[])

    docker_client = mocker.patch("routes.submission.get_docker_client").return_value
    docker_client.images.build.side_effect = fake_build
    return captured


def test_upload_assignment_autograder_uses_shared_dockerfile(client, mocker, login_as):
    from util.autograder_images import autograder_dockerfile

    assignment_id = str(uuid.uuid4())
    fake_assignment = mocker.Mock(id=assignment_id, course_id="course1")
    mock_query = mocker.patch("routes.submission.db.session.query")
    mock_query.return_value.filter_by.return_value.first.return_value = fake_assignment
    mocker.patch("util.auth.get_user_course_role", return_value="instructor")
    login_as("instructor1")
    captured = _capture_dockerfile(mocker)

    try:
        response = client.post(
            "/upload_assignment_autograder",
            data={
                "file": (io.BytesIO(b"PK"), "autograder.zip"),
                "assignment_id": assignment_id,
                "autograder_timeout": "60",
            },
            content_type="multipart/form-data",
        )
    finally:
        _cleanup_submission_dirs(assignment_id)

    assert response.status_code == 500
    assert captured["dockerfile"] == autograder_dockerfile("autograder.zip")


def test_test_autograder_submission_uses_shared_dockerfile(client, mocker, login_as):
    from util.autograder_images import autograder_dockerfile

    mocker.patch("util.auth.get_user_course_role", return_value="instructor")
    login_as("instructor1")
    captured = _capture_dockerfile(mocker)

    with pytest.raises(docker.errors.BuildError):
        client.post(
            "/test_autograder_submission",
            data={
                "submission_file": (io.BytesIO(b"print('hi')"), "calculator.py"),
                "autograder_zip": (io.BytesIO(b"PK"), "autograder.zip"),
                "course_id": "course1",
            },
            content_type="multipart/form-data",
        )

    assert captured["dockerfile"] == autograder_dockerfile("autograder.zip")


def test_grading_scores_results_without_top_level_score(app, mocker):
    """Gradescope's Java sample writes per-test scores only; the total is their sum."""
    from routes.submission import grade_staged_submission, GRADE_OUTCOME_GRADED
    from util.timing import StepTimer

    assignment = mocker.Mock(id=str(uuid.uuid4()), autograder_timeout=30)
    mocker.patch("routes.submission.db.session.rollback")
    mocker.patch("routes.submission.get_or_create_assignment_container", return_value=mocker.Mock())
    mocker.patch(
        "routes.submission.run_grading",
        return_value=mocker.Mock(
            returncode=0,
            stderr=b"",
            stdout=(
                b'{"execution_time": 12, "tests": [{"name": "a", "score": 1.0, "max_score": 1.0},'
                b' {"name": "b", "score": 0.0, "max_score": 1.0}, {"name": "c", "score": 1.0, "max_score": 1.0}]}'
            ),
        ),
    )

    outcome = grade_staged_submission(assignment, "/tmp/IntList.java", "IntList.java", StepTimer())

    assert outcome.kind == GRADE_OUTCOME_GRADED
    assert outcome.score == 2.0


# ---------------------------------------------------------------------------
# Multi-file uploads
# ---------------------------------------------------------------------------

def test_upload_submission_several_files_are_stored_as_a_zip(client, mocker):
    assignment_id = str(uuid.uuid4())
    _mock_assignment_lookups(mocker, _open_upload_assignment(mocker, ["Fraction.java", "FractionCalculator.java"]))
    add = mocker.patch("routes.submission.db.session.add")

    try:
        response = client.post(
            "/upload_submission",
            data={
                "assignment_id": assignment_id,
                "student_id": str(uuid.uuid4()),
                "files": [
                    (io.BytesIO(b"class Fraction {}"), "Fraction.java"),
                    (io.BytesIO(b"class FractionCalculator {}"), "FractionCalculator.java"),
                    (io.BytesIO(b"notes"), "notes.txt"),
                ],
            },
        )

        assert response.status_code == 200, response.get_json()
        saved = [c.args[0] for c in add.call_args_list if isinstance(c.args[0], Submission)][-1]
        assert saved.file_name == "submission.zip"
        with zipfile.ZipFile(io.BytesIO(saved.student_code_file)) as zf:
            assert sorted(zf.namelist()) == ["Fraction.java", "FractionCalculator.java", "notes.txt"]
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_several_files_missing_required(client, mocker):
    assignment_id = str(uuid.uuid4())
    _mock_assignment_lookups(mocker, _open_upload_assignment(mocker, ["Fraction.java", "FractionCalculator.java"]))

    try:
        response = client.post(
            "/upload_submission",
            data={
                "assignment_id": assignment_id,
                "student_id": str(uuid.uuid4()),
                "files": [
                    (io.BytesIO(b"class Fraction {}"), "Fraction.java"),
                    (io.BytesIO(b"x"), "Other.java"),
                ],
            },
        )

        assert response.status_code == 400
        assert "FractionCalculator.java" in response.get_json()["message"]
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_upload_submission_single_file_part_still_works(client, mocker):
    """The older single "file" part keeps the rename-to-required-name rule."""
    assignment_id = str(uuid.uuid4())
    _mock_assignment_lookups(mocker, _open_upload_assignment(mocker, ["calculator.py"]))
    add = mocker.patch("routes.submission.db.session.add")

    try:
        response = client.post(
            "/upload_submission",
            data={
                "assignment_id": assignment_id,
                "student_id": str(uuid.uuid4()),
                "files": [(io.BytesIO(b"print(1)"), "calc.py")],
            },
        )

        assert response.status_code == 200
        saved = [c.args[0] for c in add.call_args_list if isinstance(c.args[0], Submission)][-1]
        assert saved.file_name == "calculator.py"
    finally:
        _cleanup_submission_dirs(assignment_id)


def test_run_grading_sends_zip_with_extracted_files(mocker, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("calculator.py", "x = 1")
        zf.writestr("lib/helper.py", "y = 2")
    zip_path = tmp_path / "submission.zip"
    zip_path.write_bytes(buf.getvalue())
    run = mocker.patch("routes.submission.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=b"", stderr=b""))

    submission_module.run_grading(mocker.Mock(name="c"), str(zip_path), "submission.zip", 10)

    with tarfile.open(fileobj=io.BytesIO(run.call_args.kwargs["input"])) as tar:
        assert sorted(tar.getnames()) == ["calculator.py", "lib/helper.py", "submission.zip"]


def test_get_submission_details_includes_source_files(client, mocker):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Main.java", "class Main {}")
        zf.writestr("Helper.java", "class Helper {}")
    fake_submission = mocker.Mock()
    fake_submission.student_id = "stu1"
    fake_submission.assignment_id = "assgn1"
    fake_submission.file_name = "submission.zip"
    fake_submission.student_code_file = buf.getvalue()
    dummy_query = mocker.patch("routes.submission.db.session.query")
    dummy_query.return_value.filter_by.return_value.first.return_value = fake_submission
    mocker.patch("routes.submission.SubmissionSchema").return_value.dump.return_value = {"id": "sub1"}

    response = client.get("/get_submission_details?submission_id=sub1")

    assert response.status_code == 200
    assert response.get_json()["source_files"] == [
        {"path": "Main.java", "content": "class Main {}"},
        {"path": "Helper.java", "content": "class Helper {}"},
    ]


def test_submission_schema_dumps_a_compressed_zip_as_text():
    """A real (deflated) zip is not UTF-8; dumping it must not crash."""
    from api.schemas import SubmissionSchema

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Main.java", "class Main { int x = 1; }" * 20)
    sub = Submission(
        id="s1", file_name="submission.zip", submission_number=1, student_id="u", assignment_id="a",
        student_code_file=buf.getvalue(), completed=True, active=True,
    )
    dumped = SubmissionSchema().dump(sub)
    assert "File: Main.java" in dumped["student_code_file"]
