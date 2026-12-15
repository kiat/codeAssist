import uuid
import json
import sys
import io
import statistics
import csv
import tarfile
import zipfile
import subprocess
import os
import docker
import shutil
from dotenv import load_dotenv
from werkzeug.utils import secure_filename
from functools import reduce
from flask import Blueprint, request, jsonify, current_app, session, send_file
from api import db
from api.models import Assignment, Submission, User, Course, Enrollment, TestCaseResult, TestCase, SubmissionSubmitter, SUBMISSION_PENDING, SUBMISSION_RUNNING, SUBMISSION_GRADED, SUBMISSION_FAILED
from api.schemas import AssignmentSchema, SubmissionSchema, UserSchema, EnrollmentSchema
from util.errors import BadRequestError, InternalProcessingError, ConflictError, NotFoundError, ForbiddenError, ServerTimeoutError, SubmissionTimeoutError
from util.auth import get_user_course_role, require_authenticated, require_course_role
from util.csv_utils import csv_safe_cell
from util.submission_files import required_submission_files
from util.workspace import (
    read_uploads,
    require_files_present,
    source_files,
    stored_submission,
    submission_tar,
    validate_files,
)
from util.timing import StepTimer
from util.results import results_score
from util.autograder_images import autograder_dockerfile
from util.languages import assignment_language, normalize_language
from util.sandbox import (
    SANDBOX_UID,
    SANDBOX_USER,
    RUN_AUTOGRADER_AS_NOBODY,
    container_run_kwargs,
    container_sandbox_is_stale,
    run_autograder_command,
)
from datetime import datetime, timezone
from sqlalchemy import desc, func, text
from ai_feedback.integration import async_get_ai_feedback
from collections import namedtuple
from contextlib import contextmanager
import hashlib
import threading
import logging


submission = Blueprint('submission', __name__)
_docker_client = None
_container_locks = {}
_container_locks_guard = threading.Lock()
logger = logging.getLogger(__name__)


class ContainerExecTimeout(Exception):
    '''Raised when a helper `docker exec` (container cleanup, results read) times out. '''


ExecResult = namedtuple("ExecResult", ["exit_code", "output"])


def get_docker_client():
    global _docker_client
    if _docker_client is None:
        _docker_client = docker.from_env()
    return _docker_client

def get_container_lock(assignment_id):
    with _container_locks_guard:
        return _container_locks.setdefault(assignment_id, threading.Lock())

def discard_container_lock(assignment_id):
    with _container_locks_guard:
        _container_locks.pop(assignment_id, None)


def _get_engine():
    '''Indirection for db.engine, which is a read-only property and so unpatchable in tests.'''
    return db.engine


def _advisory_lock_key(assignment_id):
    '''Map an assignment id onto the signed 64-bit space pg_advisory_lock takes, via blake2b.'''
    digest = hashlib.blake2b(str(assignment_id).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def discard_container(container, reason, *args):
    '''Stop and remove a container, logging and swallowing any failure.'''
    try:
        container.stop()
        container.remove(force=True)
    except docker.errors.NotFound:
        pass
    except Exception:
        logger.warning(reason, *args, exc_info=True)


def commit_or_rollback(reason, *args, raise_message=None):
    '''Commit the session; on failure log, roll back, and raise if raise_message is set.'''
    try:
        db.session.commit()
        return True
    except Exception:
        logger.warning(reason, *args, exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            logger.warning("Failed to roll back session", exc_info=True)
        if raise_message:
            raise InternalProcessingError(raise_message)
        return False


@contextmanager
def assignment_container_lock(assignment_id):
    '''Serialise grading runs sharing one assignment's container, across threads and processes.

    Held for the whole autograder run, so an assignment grades one at a time (see #148).
    '''
    with get_container_lock(assignment_id):
        engine = _get_engine()
        if engine.dialect.name != "postgresql":
            yield
            return

        key = _advisory_lock_key(assignment_id)
        conn = engine.connect()
        try:
            conn.exec_driver_sql("SELECT pg_advisory_lock(%s)", (key,))
        except Exception:
            conn.close()
            raise
        try:
            yield
        finally:
            try:
                conn.exec_driver_sql("SELECT pg_advisory_unlock(%s)", (key,))
            except Exception:
                logger.warning(
                    "Failed to release advisory lock for assignment %s; closing "
                    "the connection will drop it",
                    assignment_id, exc_info=True
                )
            finally:
                conn.close()


def lock_student_submissions(student_id, assignment_id):
    if _get_engine().dialect.name != "postgresql":
        return
    key = _advisory_lock_key(f"{student_id}:{assignment_id}")
    db.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def activate_if_newest(submission):
    lock_student_submissions(submission.student_id, submission.assignment_id)
    newer_is_active = db.session.query(Submission.id).filter(
        Submission.student_id == submission.student_id,
        Submission.assignment_id == submission.assignment_id,
        Submission.active.is_(True),
        Submission.id != submission.id,
        Submission.submitted_at > submission.submitted_at,
    ).first() is not None
    if newer_is_active:
        return False

    db.session.query(Submission).filter(
        Submission.student_id == submission.student_id,
        Submission.assignment_id == submission.assignment_id,
        Submission.active.is_(True),
        Submission.id != submission.id,
    ).update({"active": False}, synchronize_session=False)
    submission.active = True
    return True

def exec_run_with_timeout(container, cmd, timeout=30):
    '''Run `cmd` inside `container` via `docker exec`, enforcing a hard timeout.'''
    try:
        proc = subprocess.run(
            ["docker", "exec", container.name, "sh", "-c", cmd],
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ContainerExecTimeout(
            f"docker exec timed out after {timeout}s: {cmd}"
        ) from exc
    return ExecResult(proc.returncode, (proc.stdout or b"") + (proc.stderr or b""))

ALLOWED_EXTENSIONS = {'py','zip'}

def allowed_file(filename):
    return "." in filename and \
        filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _stored_file_to_bytes(value):
    if value is None:
        return None
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    return bytes(value)


def _json_from_stored_value(value):
    raw_value = _stored_file_to_bytes(value)
    if not raw_value:
        return None
    try:
        return json.loads(raw_value.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _json_or_text_from_stored_value(value):
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value

    raw_value = _stored_file_to_bytes(value)
    if raw_value is None:
        return None

    text_value = raw_value.decode("utf-8", errors="replace")
    try:
        return json.loads(text_value)
    except json.JSONDecodeError:
        return text_value


def _verify_course_staff(assignment_id):
    """Verify the requester is course staff (instructor/TA) for the given assignment.
    Returns the authenticated user id.
    Raises ForbiddenError if not authorized.
    """
    session_user_id = session.get("user_id")
    if not session_user_id:
        raise ForbiddenError("Not authenticated. Please log in.")
    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")
    course = db.session.query(Course).filter_by(id=assignment.course_id).first()
    if not course:
        raise NotFoundError("Course not found")
    if str(course.instructor_id) == str(session_user_id):
        return session_user_id
    enrollment = db.session.query(Enrollment).filter_by(
        course_id=assignment.course_id,
        student_id=session_user_id
    ).first()
    if enrollment and str(enrollment.role).lower() in {"instructor", "ta"}:
        return session_user_id
    raise ForbiddenError("Only course staff can perform this action")


def _verify_student_owner(student_id, assignment_id=None):
    """Verify the authenticated session matches the requested student_id,
    OR the requester is course staff (instructor/TA) for the assignment's course.
    
    This allows:
    - Students to access their own submissions
    - Instructors and TAs to access student submissions for grading/regrade requests
    
    If assignment_id is provided, checks course staff permissions.
    Otherwise, only allows the student themselves.
    """
    if not student_id:
        raise BadRequestError("Missing student_id")
    session_user_id = session.get("user_id")
    if not session_user_id:
        raise ForbiddenError("Not authenticated. Please log in.")
    
    # If the user is the student themselves, allow access
    if session_user_id == student_id:
        user = db.session.query(User).filter_by(id=student_id).first()
        if not user:
            raise NotFoundError("User not found")
        return user
    
    # If assignment_id is provided, check if the requester is course staff
    if assignment_id:
        assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
        if not assignment:
            raise NotFoundError("Assignment not found")
        
        course = db.session.query(Course).filter_by(id=assignment.course_id).first()
        if not course:
            raise NotFoundError("Course not found")
        
        # Check if requester is the course instructor
        if str(course.instructor_id) == str(session_user_id):
            user = db.session.query(User).filter_by(id=student_id).first()
            if not user:
                raise NotFoundError("User not found")
            return user
        
        # Check if requester is enrolled as instructor or TA in the course
        enrollment = db.session.query(Enrollment).filter_by(
            course_id=assignment.course_id,
            student_id=session_user_id
        ).first()
        
        if enrollment and str(enrollment.role).lower() in {"instructor", "ta"}:
            user = db.session.query(User).filter_by(id=student_id).first()
            if not user:
                raise NotFoundError("User not found")
            return user

    # If we get here, the requester is not authorized
    raise ForbiddenError("You can only access your own data")

def _normalize_tag(name):
    if not name:
        return name
    if name.rfind(":") > name.rfind("/"):
        return name
    return f"{name}:latest"

SOURCE_BASELINE_PATH = "/autograder/.source_baseline"
# run autograder as nobody instead of root
AUTOGRADER_UID = SANDBOX_UID
AUTOGRADER_USER = SANDBOX_USER


def _container_image_is_stale(container, assignment):
    '''True when `container` is not running the image `autograder_image_name` resolves to now.'''
    try:
        expected_image = get_docker_client().images.get(assignment.autograder_image_name)
    except (docker.errors.ImageNotFound, docker.errors.APIError):
        expected = _normalize_tag(assignment.autograder_image_name)
        try:
            container_tags = {_normalize_tag(t) for t in container.image.tags}
        except Exception:
            return False
        return expected not in container_tags

    expected_id = getattr(expected_image, "id", None)
    container_image_id = getattr(getattr(container, "image", None), "id", None)
    if expected_id is None or container_image_id is None:
        return False
    return expected_id != container_image_id


def _snapshot_autograder_source(container, assignment):
    '''Copy /autograder/source aside at container creation so later runs can restore it.'''
    try:
        result = exec_run_with_timeout(
            container,
            f"test -d {SOURCE_BASELINE_PATH} || "
            f"{{ cp -a /autograder/source {SOURCE_BASELINE_PATH} && chmod 700 {SOURCE_BASELINE_PATH}; }}",
        )
        if result.exit_code != 0:
            logger.warning(
                "Failed to snapshot autograder source in container %s for assignment %s: %s",
                container.id, assignment.id, result.output.decode(errors="replace")
            )
    except ContainerExecTimeout:
        logger.warning(
            "Timed out snapshotting autograder source in container %s for assignment %s",
            container.id, assignment.id, exc_info=True
        )


GRADE_EXIT_RESET_FAILED = 90
GRADE_EXIT_COPY_FAILED = 91
GRADE_EXIT_TIMED_OUT = 92
GRADE_EXIT_AUTOGRADER_FAILED = 93
GRADE_EXIT_NO_RESULTS = 94
GRADE_OVERHEAD_TIMEOUT = 60
KILLED_EXIT_CODE = 137
AUTOGRADER_LOG_PATH = "/autograder/.run_autograder.log"

# Kills every process the sandbox user owns, as that user. Run as root,
# `kill -9 -1` would also kill the container's main process, and with Docker's
# init as PID 1 (util/sandbox.py) that stops the container mid-exec. Student
# and autograder code only ever run as the sandbox user, so this still clears
# everything a previous submission left behind; the init reaps them.
_KILL_SANDBOX_PROCESSES = (
    f"setpriv --reuid={AUTOGRADER_UID} --regid={AUTOGRADER_UID} --clear-groups "
    "sh -c 'kill -9 -1' 2>/dev/null"
)

_GRADE_SCRIPT = f"""
{_KILL_SANDBOX_PROCESSES}
find / /dev/shm -xdev -depth -user {AUTOGRADER_UID} -not -path '/autograder/*' -delete >&2 || exit {GRADE_EXIT_RESET_FAILED}
if [ -d {SOURCE_BASELINE_PATH} ]; then
    rm -rf /autograder/source >&2 || exit {GRADE_EXIT_RESET_FAILED}
    cp -a {SOURCE_BASELINE_PATH} /autograder/source >&2 || exit {GRADE_EXIT_RESET_FAILED}
fi
mkdir -p /autograder/submission /autograder/results >&2 || exit {GRADE_EXIT_RESET_FAILED}
find /autograder/submission /autograder/results -mindepth 1 -delete >&2 || exit {GRADE_EXIT_RESET_FAILED}
chown -R {AUTOGRADER_USER} /autograder/source /autograder/submission /autograder/results >&2 || exit {GRADE_EXIT_RESET_FAILED}

tar -x --no-same-owner -C /autograder/submission -f - >&2 || exit {GRADE_EXIT_COPY_FAILED}
# tar runs as root, so hand the extracted files to the autograder user, the
# same as the other grading paths (util/sandbox.py).
chown -R {AUTOGRADER_USER} /autograder/submission >&2 || exit {GRADE_EXIT_COPY_FAILED}
: > {AUTOGRADER_LOG_PATH} && chmod 600 {AUTOGRADER_LOG_PATH} || exit {GRADE_EXIT_RESET_FAILED}

start=$(date +%s)
HOME=/tmp timeout -s KILL "$1" setpriv --reuid={AUTOGRADER_UID} --regid={AUTOGRADER_UID} --clear-groups \
    /bin/bash /autograder/source/run_autograder >{AUTOGRADER_LOG_PATH} 2>&1 </dev/null
rc=$?
{_KILL_SANDBOX_PROCESSES}
if [ "$rc" -eq 137 ] && [ $(( $(date +%s) - start )) -ge "$1" ]; then
    exit {GRADE_EXIT_TIMED_OUT}
fi
if [ "$rc" -ne 0 ]; then
    cat {AUTOGRADER_LOG_PATH} >&2
    exit {GRADE_EXIT_AUTOGRADER_FAILED}
fi
[ -f /autograder/results/results.json ] && [ ! -L /autograder/results/results.json ] || exit {GRADE_EXIT_NO_RESULTS}
cat /autograder/results/results.json || exit {GRADE_EXIT_NO_RESULTS}
"""


def run_grading(container, file_path, filename, autograder_timeout):
    '''Reset, copy in, run autograder and read results in one docker exec.

    A .zip goes in together with its extracted files (util/workspace.py).
    '''
    with open(file_path, "rb") as f:
        tar_bytes = submission_tar(filename, f.read())
    try:
        return subprocess.run(
            ["docker", "exec", "-i", container.name, "sh", "-c", _GRADE_SCRIPT, "grade", str(autograder_timeout)],
            input=tar_bytes,
            capture_output=True,
            timeout=autograder_timeout + GRADE_OVERHEAD_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ContainerExecTimeout(
            f"grading exec timed out after {autograder_timeout + GRADE_OVERHEAD_TIMEOUT}s"
        ) from exc


GRADE_OUTCOME_GRADED = "graded"
GRADE_OUTCOME_TIMED_OUT = "timed_out"
GRADE_OUTCOME_NO_RESULTS = "no_results"
GRADE_OUTCOME_CRASHED = "crashed"
GRADE_OUTCOME_INVALID_RESULTS = "invalid_results"
GRADE_OUTCOME_INFRA_ERROR = "infra_error"

GradeOutcome = namedtuple(
    "GradeOutcome",
    ["kind", "results_json_content", "score", "execution_time", "autograder_timeout"],
    defaults=("", None, 0.0, None),
)


def grade_staged_submission(assignment, file_path, filename, timer):
    assignment_id = assignment.id
    db.session.rollback()
    timer.lap("prepare")
    with assignment_container_lock(assignment_id):
        timer.lap("lock_wait")
        container = get_or_create_assignment_container(assignment)
        timer.lap("container")

        autograder_timeout = assignment.autograder_timeout or 300
        try:
            grade_proc = run_grading(container, file_path, filename, autograder_timeout)
            returncode = grade_proc.returncode
            grade_stderr = (grade_proc.stderr or b"").decode(errors="replace")
        except ContainerExecTimeout:
            logger.warning(
                "Grading exec for assignment %s hit the %ss safety timeout; recording it as a timeout",
                assignment_id, autograder_timeout + GRADE_OVERHEAD_TIMEOUT
            )
            grade_proc = None
            returncode = GRADE_EXIT_TIMED_OUT
            grade_stderr = ""
        timer.lap("grade")

        if returncode == GRADE_EXIT_TIMED_OUT:
            reset_assignment_container(assignment)
            return GradeOutcome(GRADE_OUTCOME_TIMED_OUT, autograder_timeout=autograder_timeout)

        student_code_ran = returncode in (
            GRADE_EXIT_TIMED_OUT, GRADE_EXIT_AUTOGRADER_FAILED, GRADE_EXIT_NO_RESULTS, KILLED_EXIT_CODE
        )
        if returncode != 0 and not student_code_ran:
            logger.warning(
                "Failed to prepare container for assignment %s (exit %s), details: %s",
                assignment_id, returncode, grade_stderr
            )
            reset_assignment_container(assignment)
            return GradeOutcome(GRADE_OUTCOME_INFRA_ERROR)

        if returncode == GRADE_EXIT_NO_RESULTS:
            logger.warning(
                "Failed to retrieve results.json for assignment %s, details: %s",
                assignment_id, grade_stderr
            )
            return GradeOutcome(GRADE_OUTCOME_NO_RESULTS)

        if returncode != 0:
            reset_assignment_container(assignment)
            logger.warning(
                "Autograder failed for assignment %s (exit %s), details: %s",
                assignment_id, returncode, grade_stderr
            )
            return GradeOutcome(GRADE_OUTCOME_CRASHED)

    results_json_content = grade_proc.stdout.decode(errors="replace")
    try:
        results_payload = json.loads(results_json_content)
        if not isinstance(results_payload, dict):
            raise ValueError("results.json is not a JSON object")
        score = results_score(results_payload)
    except (json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        logger.warning(
            "Autograder returned unusable results for assignment %s: %s",
            assignment_id, exc
        )
        return GradeOutcome(GRADE_OUTCOME_INVALID_RESULTS, results_json_content=results_json_content)

    try:
        execution_time = float(results_payload.get('execution_time', 0) or 0)
    except (TypeError, ValueError):
        execution_time = 0.0

    return GradeOutcome(
        GRADE_OUTCOME_GRADED,
        results_json_content=results_json_content,
        score=score,
        execution_time=execution_time,
    )


def _run_assignment_container(assignment, container_name):
    return get_docker_client().containers.run(
        image=assignment.autograder_image_name,
        name=container_name,
        detach=True,
        tty=True,
        command="tail -f /dev/null",
        **container_run_kwargs(assignment_language(assignment)),
    )


def _remove_container_by_name(container_name, assignment):
    try:
        get_docker_client().containers.get(container_name).remove(force=True)
    except docker.errors.NotFound:
        pass
    except Exception:
        logger.warning(
            "Failed to remove leftover container %s for assignment %s",
            container_name, assignment.id, exc_info=True
        )
        raise InternalProcessingError("Failed to create assignment container")


def get_or_create_assignment_container(assignment):
    '''
    Returns a running container dedicated to this assignment, reusing
    assignment.container_id when possible instead of creating a new
    container per submission. Recreates the container if it was removed
    or if the autograder image has changed.
    '''
    db.session.refresh(assignment)

    container_name = f"assignment_container_{assignment.id}"
    container = None

    if assignment.container_id:
        try:
            container = get_docker_client().containers.get(assignment.container_id)
        except docker.errors.NotFound:
            container = None
        except Exception as e:
            logger.warning(
                "Unexpected error getting container %s for assignment %s: %s",
                assignment.container_id, assignment.id, e
            )
            container = None

    # Check if image has changed since container creation.
    # Discard container if autograder image does not match anymore
    if container is not None:
        try:
            container.reload()
            if _container_image_is_stale(container, assignment) or container_sandbox_is_stale(
                container, assignment_language(assignment)
            ):
                discard_container(
                    container,
                    "Failed to stop/remove stale container %s for assignment %s",
                    container.id, assignment.id
                )
                container = None
        except docker.errors.NotFound:
            container = None
        except docker.errors.APIError:
            container = None

    created = False
    if container is None:
        # Create container
        try:
            container = _run_assignment_container(assignment, container_name)
        except docker.errors.APIError as e:
            if e.status_code != 409:
                raise
            _remove_container_by_name(container_name, assignment)
            try:
                container = _run_assignment_container(assignment, container_name)
            except docker.errors.APIError:
                logger.warning(
                    "Failed to create container %s for assignment %s after removing the old one",
                    container_name, assignment.id, exc_info=True
                )
                raise InternalProcessingError("Failed to create assignment container")
        created = True

    try:
        container.reload()
        status = container.status
    except docker.errors.APIError:
        status = None
    if status is not None and status != "running":
        try:
            container.start()
            container.reload()
        except Exception:
            logger.warning(
                "Failed to start container %s for assignment %s",
                container.id, assignment.id, exc_info=True
            )
            raise InternalProcessingError("Failed to restart container")

    if created:
        _snapshot_autograder_source(container, assignment)

    if assignment.container_id != container.id:
        # Persist through a short-lived connection of its own rather than
        # db.session.commit(). This is a shared helper: committing the caller's
        # session would also flush whatever unrelated changes it happens to be
        # carrying, which is not this function's business.
        try:
            with _get_engine().begin() as conn:
                conn.execute(
                    Assignment.__table__.update()
                    .where(Assignment.__table__.c.id == assignment.id)
                    .values(container_id=container.id)
                )
        except Exception:
            discard_container(
                container,
                "Failed to stop/remove container %s for assignment %s after write failure",
                container.id, assignment.id
            )
            logger.warning(
                "Failed to persist container %s for assignment %s to database",
                container.id, assignment.id, exc_info=True
            )
            raise InternalProcessingError("Failed to commit container_id to database")

        # Refresh the caller's view without marking the row dirty in its session.
        db.session.expire(assignment, ["container_id"])

    return container


def reset_assignment_container(assignment):
    '''Discards the persistent container for an assignment, e.g. after a stuck/timed-out run.

    Never raises: callers are already handling a failure and still have a row to write.
    '''
    if not assignment.container_id:
        return
    try:
        container = get_docker_client().containers.get(assignment.container_id)
    except docker.errors.NotFound:
        container = None
    except Exception:
        logger.warning(
            "Error looking up container %s for assignment %s; clearing container_id anyway",
            assignment.container_id, assignment.id, exc_info=True
        )
        container = None

    if container is not None:
        discard_container(
            container,
            "Error discarding container %s for assignment %s; clearing container_id anyway",
            assignment.container_id, assignment.id
        )

    assignment.container_id = None
    commit_or_rollback("Failed to clear container_id for assignment %s", assignment.id)

def stage_submission(submissions_dir, file, filename):
    os.makedirs(submissions_dir, exist_ok=True)
    file_path = os.path.join(submissions_dir, filename)
    file.save(file_path)
    return file_path


def stage_upload(submissions_dir, uploads, assignment):
    '''Save an upload of one or more files for grading. Returns (filename, file_path).

    One file keeps today's rules: with exactly one required name it is saved
    under that name (the extension must match). Several files must include
    every required file, and are stored and graded as one zip, see
    util/workspace.py.
    '''
    required_files = required_submission_files(assignment)
    if len(uploads) > 1:
        files = validate_files(read_uploads(uploads))
        require_files_present(files, required_files)
        filename, data = stored_submission(files)
        os.makedirs(submissions_dir, exist_ok=True)
        file_path = os.path.join(submissions_dir, filename)
        with open(file_path, "wb") as f:
            f.write(data)
        return filename, file_path

    file = uploads[0]
    filename = secure_filename(file.filename)
    # With one required file name, save the upload under it so the autograder
    # finds it. Several required names means a zip; that is left as uploaded.
    if len(required_files) == 1:
        required_name = required_files[0]
        if os.path.splitext(filename)[1].lower() != os.path.splitext(required_name)[1].lower():
            raise BadRequestError(f"This assignment requires a file named {required_name}")
        filename = required_name
    return filename, stage_submission(submissions_dir, file, filename)

def archive_dir(assignment_id, submission_id):
    current_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(current_dir, 'upload_autograder', 'archive', str(assignment_id), str(submission_id))

def staging_dir(assignment_id, submission_id):
    current_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(current_dir, 'upload_autograder', 'runs', str(assignment_id), 'submission', str(submission_id))

def results_staging_path(assignment_id, student_id, submission_id):
    current_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(current_dir, 'upload_autograder', 'runs', str(assignment_id), str(student_id), 'results', f"results_{submission_id}.json")

def _remove_empty_dirs(*paths):
    '''Remove each path if it is an empty directory. '''
    for path in paths:
        if not path:
            continue
        try:
            os.rmdir(path)
        except OSError:
            pass


def archive_staged_files(assignment_id, submission_id, submissions_dir, results_file_path=None):
    dest = archive_dir(assignment_id, submission_id)
    os.makedirs(dest, exist_ok=True)

    if os.path.isdir(submissions_dir):
        for name in os.listdir(submissions_dir):
            shutil.move(os.path.join(submissions_dir, name), os.path.join(dest, name))
        shutil.rmtree(submissions_dir, ignore_errors=True)

    if results_file_path and os.path.isfile(results_file_path):
        shutil.move(results_file_path, os.path.join(dest, os.path.basename(results_file_path)))

    # Leave no empty scaffolding behind: runs/ should only hold in-progress work.
    results_parent = os.path.dirname(results_file_path) if results_file_path else None
    _remove_empty_dirs(
        os.path.dirname(submissions_dir),
        results_parent,
        os.path.dirname(results_parent) if results_parent else None,
    )

    return dest

def _malformed_results_payload(raw_output):
    '''A results-shaped record standing in for output the autograder mangled.'''
    return {
        "tests": [
            {
                "name": "Autograder Error",
                "score": 0,
                "max_score": 0,
                "status": "failed",
                "output": (
                    "The autograder finished but did not produce usable results. "
                    "Please contact your instructor.\n\n"
                    f"{(raw_output or '')[:4000]}"
                ),
            }
        ],
        "leaderboard": [],
        "visibility": "visible",
        "execution_time": "0.00",
        "score": 0,
    }


def _autograder_crash_payload():
    '''A results-shaped record for an autograder that exited non-zero.

    stderr is logged server-side only: the instructor's script can print hidden
    test names or paths that students should not see.
    '''
    return {
        "tests": [
            {
                "name": "Autograder Error",
                "score": 0,
                "max_score": 0,
                "status": "failed",
                "output": (
                    "The autograder crashed before producing results. "
                    "Please contact your instructor."
                ),
            }
        ],
        "leaderboard": [],
        "visibility": "visible",
        "execution_time": "0.00",
        "score": 0,
    }


def _timeout_payload(autograder_timeout):
    return {
        "tests": [
            {
                "name": "Submission Timeout",
                "score": 0,
                "max_score": 0,
                "status": "failed",
                "output": "The submission did not complete within the time limit."
            }
        ],
        "leaderboard": [],
        "visibility": "visible",
        "execution_time": f"{autograder_timeout:.2f}",
        "score": 0
    }


def _failed_outcome_payload(outcome):
    if outcome.kind == GRADE_OUTCOME_TIMED_OUT:
        return _timeout_payload(outcome.autograder_timeout), float(outcome.autograder_timeout)
    if outcome.kind == GRADE_OUTCOME_NO_RESULTS:
        return _malformed_results_payload(""), 0.0
    if outcome.kind == GRADE_OUTCOME_CRASHED:
        return _autograder_crash_payload(), 0.0
    return _malformed_results_payload(outcome.results_json_content), 0.0


def _create_pending_submission(submission_id, filename, file_path, student_id, assignment_id):
    lock_student_submissions(student_id, assignment_id)
    submission_count = db.session.query(Submission).filter_by(
        student_id=student_id, assignment_id=assignment_id
    ).count()

    new_submission = Submission(
        id=str(submission_id),
        file_name=filename,
        student_id=str(uuid.UUID(student_id)),
        assignment_id=str(uuid.UUID(assignment_id)),
        student_code_file=open(file_path, 'rb').read(),
        results=None,
        score=None,
        execution_time=0.0,
        submitted_at=datetime.now(timezone.utc),
        active=False,
        completed=False,
        status=SUBMISSION_PENDING,
        submission_number=submission_count + 1,
        ai_feedback=None,
    )
    db.session.add(new_submission)
    commit_or_rollback(
        "Failed to record pending submission %s for assignment %s",
        submission_id, assignment_id,
        raise_message="Failed to record submission"
    )
    return new_submission


def _apply_grade_visibility(submission_dict, assignment, requester_id):
    """Redact score/results/ai_feedback from a serialized submission when the
    requester is the owning student and the assignment is holding grades until
    publish. Course staff (instructor/TA) always see the full payload
    regardless of publish state.
    """
    is_staff = get_user_course_role(requester_id, assignment.course_id) in {"instructor", "ta"}
    visible = bool(is_staff or assignment.grades_visible_to_students)
    # Named "grades_visible" (not "grades_published") to avoid colliding with
    # Assignment.grades_published, which means something different: this key
    # is "can this requester see the grade right now", not "has the
    # instructor published grades" (the assignment can be visible to the
    # requester because they're staff, or because hold_grades is off).
    submission_dict["grades_visible"] = visible
    if not visible:
        submission_dict["score"] = None
        submission_dict["results"] = None
        submission_dict["ai_feedback"] = None
    return submission_dict

@submission.route('/get_submissions', methods=["GET"])
def get_submissions():
    '''
    /get_submissions gets all submissions by a student for an assignment
    Requires from the frontend a JSON containing:
    @param student_id       the id of a student
    @param assignment_id    the id of an assignment
    '''
    student_id = request.args.get("student_id")
    assignment_id = request.args.get("assignment_id")

    if not student_id or not assignment_id:
        raise BadRequestError("Missing student_id or assignment_id")

    _verify_student_owner(student_id, assignment_id)

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    submissions = db.session.query(Submission).filter_by(
        student_id=student_id,
        assignment_id=assignment_id
    ).all()

    if not submissions:
        raise NotFoundError("No submissions found for the provided student and assignment")
    submission_schema = SubmissionSchema(many=True)
    result = submission_schema.dump(submissions)
    result = [_apply_grade_visibility(s, assignment, session.get("user_id")) for s in result]

    return jsonify(result)


    
@submission.route('/upload_submission', methods=["POST"])
def upload_submission():
    timer = StepTimer()
    # One file as "file", or several as repeated "files" parts.
    uploads = request.files.getlist("files") or request.files.getlist("file")
    if not uploads:
        raise BadRequestError("No file part")
    assignment_id = request.form.get("assignment_id")
    student_id = request.form.get("student_id")
    if not assignment_id or not student_id or not all(upload.filename for upload in uploads):
        raise BadRequestError("Missing required fields")

    # Note: We intentionally do NOT pass assignment_id here.
    # Instructors/TAs should not upload submissions on behalf of students.
    _verify_student_owner(student_id)

    from api.models import AssignmentExtension
    from datetime import datetime, timezone

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    # Enforce submission method restriction
    if not assignment.allow_file_upload:
        raise BadRequestError("File uploads are not allowed for this assignment.")

    # Retreive any extension for this student
    extension = db.session.query(AssignmentExtension).filter_by(
        assignment_id=assignment_id,
        student_id=student_id
    ).first()

    # Determine applicable dates & use extension if it exists
    release_date = extension.release_date_extension if extension and extension.release_date_extension else assignment.published_date
    due_date = extension.due_date_extension if extension and extension.due_date_extension else assignment.due_date
    late_due_date = extension.late_due_date_extension if extension and extension.late_due_date_extension else assignment.late_due_date

    now = datetime.now(timezone.utc)

    # Assignment must be published
    if not assignment.published:
        raise BadRequestError("Assignment is not published yet.")

    # Must not be before release date
    if release_date and now < release_date:
        raise BadRequestError("Cannot submit before the release date.")

    # Must not be past due/late due window
    if due_date and now > due_date:
        if assignment.late_submission:
            if late_due_date and now > late_due_date:
                raise BadRequestError("Submission period has ended (past late due date).")
        else:
            raise BadRequestError("Submission period has ended (past due date).")


    timer.lap("validate")
    submission_id = uuid.uuid4()
    submissions_dir = staging_dir(assignment_id, submission_id)

    filename, file_path = stage_upload(submissions_dir, uploads, assignment)
    timer.lap("stage")
    handed_to_worker = False
    try:
        #get autograder if it exists
        assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()


        if not assignment or not assignment.autograder_image_name or assignment.autograder_image_name.strip() == "":
            lock_student_submissions(student_id, assignment_id)
            submission_count = db.session.query(Submission).filter_by(student_id=student_id, assignment_id=assignment_id).count()
            old = db.session.query(Submission).filter_by(student_id=student_id, assignment_id=assignment_id, active=True)
            if old:
                old.update({'active': False})
        
            new_submission = Submission(
                id=submission_id,
                file_name=filename,
                student_id=uuid.UUID(student_id),
                assignment_id=uuid.UUID(assignment_id),
                student_code_file=open(file_path, 'rb').read(),
                results=None,
                score=None,
                execution_time=0.0,
                submitted_at=datetime.now(timezone.utc),
                active=True,
                completed=True,
                submission_number=submission_count + 1,
                ai_feedback=None
            )

            db.session.add(new_submission)
            db.session.commit()
            archive_staged_files(assignment_id, submission_id, submissions_dir)

            return jsonify({
                "message": "Submission uploaded. No autograder found.",
                "submissionID": str(new_submission.id)
            }), 200

        new_submission = _create_pending_submission(
            submission_id, filename, file_path, student_id, assignment_id
        )
        timer.lap("record")

        from routes.grading_tasks import grade_submission
        try:
            grade_submission.delay(str(submission_id))
        except Exception:
            logger.exception("Failed to enqueue grading for submission %s", submission_id)
            db.session.delete(new_submission)
            commit_or_rollback("Failed to remove unqueued submission %s", submission_id)
            raise InternalProcessingError("Grading is temporarily unavailable, please try again")
        handed_to_worker = True
        timer.lap("enqueue")

        return jsonify({
            "message": "Submission received and queued for grading",
            "submissionID": str(submission_id),
            "status": SUBMISSION_PENDING,
        }), 202
    finally:
        if not handed_to_worker:
            shutil.rmtree(submissions_dir, ignore_errors=True)
        logger.info(
            "upload_timing assignment=%s submission=%s %s",
            assignment_id, submission_id, json.dumps(timer.as_dict())
        )


@submission.route('/upload_assignment_autograder', methods=["POST"])
def upload_assignment_autograder():
    if "file" not in request.files:
        raise BadRequestError("No file part")
    file = request.files["file"]
    assignment_id = request.form.get("assignment_id")
    autograder_timeout = request.form.get("autograder_timeout")
    if not assignment_id or not file.filename:
        raise BadRequestError("Missing required fields")

    require_authenticated()

    assignment_for_auth = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment_for_auth:
        raise NotFoundError("Assignment not found")

    require_course_role(assignment_for_auth.course_id, {"instructor", "ta"}, "Only instructors or TAs can upload an autograder")

    if autograder_timeout is not None:
        try:
            autograder_timeout = int(autograder_timeout)
        except ValueError:
            raise BadRequestError("autograder_timeout must be a whole number of seconds")
        if autograder_timeout < 1:
            raise BadRequestError("autograder_timeout must be at least 1 second")

    # Set up paths
    current_dir = os.path.dirname(os.path.abspath(__file__))
    assignment_dir = os.path.join(current_dir, 'upload_autograder', 'runs', assignment_id)
    os.makedirs(assignment_dir, exist_ok=True)

    # Remove old zip files
    for filename in os.listdir(assignment_dir):
        if filename.endswith(".zip"):
            os.remove(os.path.join(assignment_dir, filename))

    # Save new zip file
    filename = secure_filename(file.filename)
    filepath = os.path.join(assignment_dir, filename)
    file.save(filepath)

    # Check assignment exists
    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    # Write Dockerfile
    dockerfile_content = autograder_dockerfile(filename)
    with open(os.path.join(assignment_dir, 'Dockerfile'), 'w') as f:
        f.write(dockerfile_content)

    # Build image
    try:
        image_name = f"autograder-{assignment_id}"
        get_docker_client().images.build(path=assignment_dir, tag=image_name)
    except docker.errors.BuildError as e:
        print("Build failed:", e)
        raise InternalProcessingError("Failed to build Docker image")

    # Save image name and timeout to assignment
    assignment.autograder_image_name = image_name
    assignment.autograder_timeout = autograder_timeout
    lock_id = assignment.id
    db.session.commit()

    # Eager container creation
    with assignment_container_lock(lock_id):
        reset_assignment_container(assignment)
        try:
            get_or_create_assignment_container(assignment)
        except Exception:
            logger.warning(
                "Eager container creation failed for assignment %s; will retry on first submission",
                assignment.id, exc_info=True
            )

    return jsonify({
        "message": "Autograder uploaded and Docker image built successfully",
        "image_name": image_name
    }), 200


@submission.route('/get_results', methods=["GET"])
def get_results():
    '''
    /get_results gets reseults of a student's submission
    useful for instructor side view to view student's results
    Requires from the frontend a JSON containing:
    @param email       the email_address of a student
    @param assignment_id    the id of an assignment
    '''
    email = request.args.get("email")
    assignment_id = request.args.get("assignment_id")

    student = db.session.query(User).filter_by(email_address=email).first()
    if not student:
        raise NotFoundError("User not found")

    student_id = student.id

    # Security: Verify the requester owns the data or is course staff
    _verify_student_owner(student_id, assignment_id)

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    submission = (db.session.query(Submission)
                    .filter_by(student_id=student_id, assignment_id=assignment_id, status=SUBMISSION_GRADED)
                    .order_by(desc(Submission.submitted_at)).limit(1))
    submission = SubmissionSchema().dump(submission, many=True)
    requester_id = session.get("user_id")
    submission = [_apply_grade_visibility(s, assignment, requester_id) for s in submission]

    return jsonify(submission)


@submission.route('/get_latest_submission', methods=["GET"])
def get_latest_submission():
    student_id = request.args.get("student_id")
    assignment_id = request.args.get("assignment_id")

    if not student_id or not assignment_id:
        raise BadRequestError("Missing student_id or assignment_id")

    _verify_student_owner(student_id, assignment_id)

    assignment = Assignment.query.filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    # Query for the latest submission based on the submitted time
    latest_submission = Submission.query.filter_by(
        student_id=student_id,
        assignment_id=assignment_id,
        status=SUBMISSION_GRADED,
    ).order_by(Submission.submitted_at.desc()).first()

    # Serialize the submission data
    submission_schema = SubmissionSchema()

    if not latest_submission:
        # Return an empty object instead of an error
        return jsonify({"message": "No submissions found", "data": submission_schema.dump(None)}), 200

    submission_data = submission_schema.dump(latest_submission)
    submission_data = _apply_grade_visibility(submission_data, assignment, session.get("user_id"))
    return jsonify(submission_data), 200

@submission.route('/get_all_assignment_submissions', methods=["GET"])
def get_all_assignment_submissions():
    assignment_id = request.args.get("assignment_id")

    if not assignment_id:
        raise BadRequestError("Missing assignment_id")

    # Security: Verify the requester is course staff or admin
    _verify_course_staff(assignment_id)

    # Query for all submissions related to the assignment
    all_submissions = Submission.query.filter_by(
        assignment_id=assignment_id
    ).order_by(Submission.submitted_at.desc()).all()

    if not all_submissions:
        raise NotFoundError("No submissions found for this assignment")

    # Serialize the submission data
    submissions_schema = SubmissionSchema(many=True)  # Set 'many=True' to handle multiple objects
    submissions_data = submissions_schema.dump(all_submissions)

    return jsonify(submissions_data), 200

@submission.route('/publish_grades', methods=["POST"])
def publish_grades():
    '''
    /publish_grades toggles whether an assignment's grades are visible to students.
    Requires from the frontend a JSON containing:
    @param assignment_id    the id of the assignment
    @param published        boolean, True to publish grades, False to unpublish
    '''
    data = request.json or {}
    assignment_id = data.get("assignment_id")
    published = data.get("published")

    if not assignment_id or not isinstance(published, bool):
        raise BadRequestError("Missing assignment_id or published (boolean)")

    assignment_obj = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment_obj:
        raise NotFoundError("Assignment not found")

    require_course_role(assignment_obj.course_id, {"instructor", "ta"}, "Only instructors or TAs can publish grades")

    if not assignment_obj.hold_grades:
        raise BadRequestError("This assignment is not holding grades")

    assignment_obj.grades_published = published
    assignment_obj.grades_published_at = datetime.now(timezone.utc) if published else None

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise InternalProcessingError("Failed to update grade publish status")

    return jsonify({
        "assignment_id": assignment_id,
        "grades_published": assignment_obj.grades_published,
        "grades_published_at": assignment_obj.grades_published_at.isoformat() if assignment_obj.grades_published_at else None,
    }), 200


def _percentage_histogram(scores, max_points):
    """10 fixed-width buckets over [0, max_points]. Scores outside that
    range (extra credit above max_points, or a negative score, which
    Submission.score has no DB constraint against) get their own overflow/
    underflow bucket rather than being silently clamped into 0-10%/90-100%.
    """
    bucket_width = max_points / 10
    buckets = [0] * 10
    overflow = 0
    underflow = 0
    for s in scores:
        if s < 0:
            underflow += 1
            continue
        if s > max_points:
            overflow += 1
            continue
        # min(..., 9) so a score exactly equal to max_points lands in the
        # last bucket (90-100%) instead of a nonexistent 11th bucket. The
        # tiny epsilon guards against float division landing just under an
        # exact bucket boundary (e.g. 3.3 / 1.1 == 2.9999999999999996) and
        # misclassifying a boundary score into the bucket below it.
        idx = min(int(s / bucket_width + 1e-9), 9)
        buckets[idx] += 1

    histogram = [
        {
            "label": f"{i * 10}-{(i + 1) * 10}%",
            "bucket_start": round(i * bucket_width, 2),
            "bucket_end": round((i + 1) * bucket_width, 2),
            "count": buckets[i],
        }
        for i in range(10)
    ]
    if underflow:
        histogram.insert(0, {"label": "<0%", "bucket_start": None, "bucket_end": 0, "count": underflow})
    if overflow:
        histogram.append({"label": ">100%", "bucket_start": max_points, "bucket_end": None, "count": overflow})
    return histogram


def _raw_histogram(scores, score_min, score_max):
    """Fallback bucketing when the assignment has no autograder_points (or
    it's 0) to build percentage buckets against: 10 fixed-width buckets over
    the observed score range instead.
    """
    if score_min == score_max:
        # A single submission, or every graded score being identical, can't
        # be split into 10 non-degenerate buckets.
        return [{
            "label": f"{score_min:g}",
            "bucket_start": score_min,
            "bucket_end": score_min,
            "count": len(scores),
        }]

    bucket_width = (score_max - score_min) / 10
    buckets = [0] * 10
    for s in scores:
        idx = min(int((s - score_min) / bucket_width + 1e-9), 9)
        buckets[idx] += 1

    return [
        {
            "label": f"{score_min + i * bucket_width:.1f}-{score_min + (i + 1) * bucket_width:.1f}",
            "bucket_start": round(score_min + i * bucket_width, 2),
            "bucket_end": round(score_min + (i + 1) * bucket_width, 2),
            "count": buckets[i],
        }
        for i in range(10)
    ]


def _effective_max_points(active_submissions, assignment_max_points):
    """Resolve the single point total to draw the score distribution against.

    Prefer Assignment.autograder_points: it is a persisted field (defaulted
    to 100 at creation and editable in assignment settings), so it gives a
    stable denominator that does not shift as submissions arrive. Deriving it
    from submissions instead -- taking the max test-total across results.json
    blobs -- distorts every percentage whenever the autograder rubric changed
    mid-assignment (submissions graded out of 10 shown against a max of 20).

    Fall back to the results-derived total only when autograder_points is
    unset / 0, so assignments created before the field existed still work.
    """
    if assignment_max_points and assignment_max_points > 0:
        return assignment_max_points

    computed_max = 0
    for sub in active_submissions:
        data = _json_from_stored_value(sub.results)
        if not isinstance(data, dict):
            continue
        total = sum((t.get("max_score", 0) or 0) for t in (data.get("tests") or []))
        computed_max = max(computed_max, total)
    return computed_max if computed_max > 0 else assignment_max_points


def _compute_grade_statistics(scores, max_points):
    count = len(scores)
    if count == 0:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
            "stdev": None,
            "max_points": max_points,
            "mode": "percentage" if (max_points and max_points > 0) else "raw",
            "histogram": [],
        }

    score_min = min(scores)
    score_max = max(scores)

    if max_points and max_points > 0:
        histogram = _percentage_histogram(scores, max_points)
        mode = "percentage"
    else:
        histogram = _raw_histogram(scores, score_min, score_max)
        mode = "raw"

    return {
        "count": count,
        "mean": round(statistics.mean(scores), 2),
        "median": round(statistics.median(scores), 2),
        "min": score_min,
        "max": score_max,
        # Population stdev, not sample stdev: `scores` is the entire set of
        # graded submissions for this assignment, not a sample drawn from a
        # larger population. Also defined for n == 1 (returns 0.0), which
        # avoids a separate low-n guard that statistics.stdev would need.
        "stdev": round(statistics.pstdev(scores), 2),
        "max_points": max_points,
        "mode": mode,
        "histogram": histogram,
    }


@submission.route('/get_grade_statistics', methods=["GET"])
def get_grade_statistics():
    '''
    /get_grade_statistics computes summary stats (mean, median, min, max,
    stdev) and a histogram of the score distribution for an assignment's
    graded submissions.
    @param assignment_id  the id of the assignment
    '''
    assignment_id = request.args.get("assignment_id")
    if not assignment_id:
        raise BadRequestError("Missing assignment_id")

    # Security: Verify the requester is course staff or admin
    _verify_course_staff(assignment_id)

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    # Only the active submission counts per student, and only if it's been
    # graded (an active submission can still have score == None while
    # autograding/AI feedback is in progress).
    active_submissions = Submission.query.filter_by(
        assignment_id=assignment_id, active=True
    ).all()
    scores = [s.score for s in active_submissions if s.score is not None]
    max_points = _effective_max_points(active_submissions, assignment.autograder_points)

    stats = _compute_grade_statistics(scores, max_points)
    return jsonify(stats), 200


@submission.route('/export_evaluations', methods=["GET"])
def export_evaluations():
    '''
    /export_evaluations builds and streams a zip file containing one CSV per
    autograder test (keyed by each test's "name" in the submission's
    results.json), each listing every enrolled student's result for that
    test ("no submission" for students who never submitted).
    @param assignment_id  the id of the assignment
    '''
    assignment_id = request.args.get("assignment_id")
    if not assignment_id:
        raise BadRequestError("Missing assignment_id")

    # Security: Verify the requester is course staff or admin
    _verify_course_staff(assignment_id)

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    active_submissions = Submission.query.filter_by(
        assignment_id=assignment_id, active=True
    ).order_by(Submission.submitted_at.asc()).all()
    submission_by_student = {sub.student_id: sub for sub in active_submissions}

    # Roster = everyone currently enrolled as a student, plus anyone who has a
    # graded submission but is no longer enrolled (leaving a course deletes the
    # Enrollment row but not the Submission). Basing it on enrollment alone
    # would silently drop a student who submitted and then dropped the course;
    # get_grade_statistics already counts those submissions, so this keeps the
    # export consistent with the stats. Students with no submission still get a
    # "no submission" row.
    enrolled_ids = {
        row[0]
        for row in db.session.query(Enrollment.student_id).filter(
            Enrollment.course_id == assignment.course_id,
            func.lower(Enrollment.role) == "student",
        )
    }
    roster_ids = enrolled_ids | set(submission_by_student.keys())
    roster = (
        db.session.query(User)
        .filter(User.id.in_(roster_ids))
        .order_by(User.name.asc(), User.id.asc())
        .all()
        if roster_ids
        else []
    )

    # Parse each submission's results.json (stored as a raw blob on
    # Submission.results) once, keyed by student id then test name, and
    # track the order test names first appear in so spreadsheets follow the
    # assignment's actual test order rather than an arbitrary one. Also
    # remember each test's "number" (e.g. "2.3"), if the autograder set one,
    # since test names are often full sentences/expressions (e.g. "Evaluate
    # 8 / 4 * 2") that lose their meaning once filename-sanitized.
    tests_by_student = {}
    test_name_order = []
    seen_names = set()
    number_by_name = {}
    for sub in active_submissions:
        tests_by_name = {}
        data = _json_from_stored_value(sub.results)
        if isinstance(data, dict):
            for test in data.get("tests", []) or []:
                name = test.get("name")
                if not name:
                    continue
                tests_by_name[name] = test
                if name not in seen_names:
                    seen_names.add(name)
                    test_name_order.append(name)
                    number_by_name[name] = test.get("number")
        tests_by_student[sub.student_id] = tests_by_name

    zip_buffer = io.BytesIO()
    used_names = {}

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        if not test_name_order:
            zf.writestr(
                "README.txt",
                "No graded test results found for this assignment yet.\n",
            )
        for name in test_name_order:
            csv_buffer = io.StringIO()
            writer = csv.writer(csv_buffer)
            writer.writerow([
                "question",
                "student_name",
                "student_email",
                "enrolled",
                "status",
                "score",
                "max_score",
                "output",
                "expected_output",
            ])
            for student in roster:
                enrolled = "yes" if student.id in enrolled_ids else "no"
                if student.id not in submission_by_student:
                    row = [name, student.name, student.email_address, enrolled,
                           "no submission", "", "", "", ""]
                else:
                    test = tests_by_student.get(student.id, {}).get(name, {})
                    row = [
                        name,
                        student.name,
                        student.email_address,
                        enrolled,
                        test.get("status", ""),
                        test.get("score", ""),
                        test.get("max_score", ""),
                        test.get("output", ""),
                        test.get("expected_output", ""),
                    ]
                # Neutralize spreadsheet formula injection: autograder output is
                # student program stdout, and student name/email are user-set.
                writer.writerow([csv_safe_cell(cell) for cell in row])

            # Prefer the autograder's own question number for the filename
            # (e.g. "Question_2.3.csv") since test names are often full
            # sentences/expressions that don't survive filename-sanitizing
            # intact (e.g. "Evaluate 8 / 4 * 2" -> "Evaluate_8_4__2"). The
            # full name is still preserved as the "question" column above.
            number = number_by_name.get(name)
            if number:
                base_label = secure_filename(f"Question_{number}") or "question"
            else:
                base_label = secure_filename(name) or "question"
            count = used_names.get(base_label, 0)
            used_names[base_label] = count + 1
            file_name = f"{base_label}.csv" if count == 0 else f"{base_label}_{count}.csv"
            zf.writestr(file_name, csv_buffer.getvalue())

    zip_buffer.seek(0)
    download_name = f"{secure_filename(assignment.name or str(assignment_id))}_evaluations.zip"

    return send_file(
        zip_buffer,
        mimetype="application/zip",
        as_attachment=True,
        download_name=download_name,
    )


@submission.route('/export_submissions', methods=["GET"])
def export_submissions():
    '''
    /export_submissions builds and streams a zip file containing every
    student's active (latest) submission code file for an assignment,
    plus a JSON metadata file per submission (score, execution_time,
    test case pass/fail breakdown, AI feedback text).
    @param assignment_id  the id of the assignment
    '''
    assignment_id = request.args.get("assignment_id")
    if not assignment_id:
        raise BadRequestError("Missing assignment_id")

    # Security: Verify the requester is course staff or admin
    _verify_course_staff(assignment_id)

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    active_submissions = Submission.query.filter_by(
        assignment_id=assignment_id, active=True
    ).order_by(Submission.submitted_at.asc()).all()

    zip_buffer = io.BytesIO()
    used_names = {}

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        if not active_submissions:
            zf.writestr(
                "README.txt",
                "No active submissions found for this assignment yet.\n",
            )
        for sub in active_submissions:
            student = db.session.query(User).filter_by(id=sub.student_id).first()

            co_submitter_rows = db.session.query(SubmissionSubmitter).filter_by(
                submission_id=sub.id
            ).all()
            submitter_ids = {str(r.submitter_id) for r in co_submitter_rows}
            submitter_ids.add(str(sub.student_id))
            submitter_users = db.session.query(User).filter(
                User.id.in_(submitter_ids)
            ).all() if submitter_ids else []
            submitter_names = sorted(u.name for u in submitter_users) or (
                [student.name] if student else ["unknown_student"]
            )
            submitter_metadata = sorted(
                [
                    {
                        "id": str(u.id),
                        "name": u.name,
                        "email": u.email_address,
                        "sis_user_id": u.sis_user_id,
                    }
                    for u in submitter_users
                ],
                key=lambda u: u["name"] or "",
            )

            base_label = secure_filename(
                (student.sis_user_id if student else None) or str(sub.student_id)
            ) or str(sub.student_id)
            count = used_names.get(base_label, 0)
            used_names[base_label] = count + 1
            folder_name = base_label if count == 0 else f"{base_label}_{count}"

            code_bytes = _stored_file_to_bytes(sub.student_code_file)
            code_filename = secure_filename(sub.file_name or "submission")
            zf.writestr(f"{folder_name}/{code_filename}", code_bytes or b"")

            results_bytes = _stored_file_to_bytes(sub.results)
            autograder_results = _json_from_stored_value(sub.results)
            if results_bytes:
                zf.writestr(f"{folder_name}/results.json", results_bytes)

            test_case_rows = db.session.query(TestCaseResult, TestCase).join(
                TestCase, TestCaseResult.test_case_id == TestCase.id
            ).filter(TestCaseResult.submission_id == sub.id).all()

            metadata = {
                "submission_id": str(sub.id),
                "student_id": str(sub.student_id),
                "student_name": student.name if student else None,
                "student_email": student.email_address if student else None,
                "student_sis_user_id": student.sis_user_id if student else None,
                "group_submitters": submitter_names,
                "submitters": submitter_metadata,
                "file_name": sub.file_name,
                "submission_number": sub.submission_number,
                "submitted_at": sub.submitted_at.isoformat() if sub.submitted_at else None,
                "score": sub.score,
                "execution_time": sub.execution_time,
                "completed": sub.completed,
                "ai_feedback": _json_or_text_from_stored_value(sub.ai_feedback),
                "autograder_results": autograder_results,
                "test_case_results": [
                    {
                        "test_case_name": tc.test_case_name,
                        "passed": result.passed,
                        "student_output": result.student_output,
                        "expected_output": tc.expected_output,
                    }
                    for result, tc in test_case_rows
                ],
            }
            zf.writestr(
                f"{folder_name}/metadata.json",
                json.dumps(metadata, indent=2, default=str),
            )

    zip_buffer.seek(0)
    download_name = f"{secure_filename(assignment.name or str(assignment_id))}_submissions.zip"

    return send_file(
        zip_buffer,
        mimetype="application/zip",
        as_attachment=True,
        download_name=download_name,
    )

@submission.route('/export_grades_csv', methods=["GET"])
def export_grades_csv():
    assignment_id = request.args.get("assignment_id")
    if not assignment_id:
        raise BadRequestError("Missing assignment_id")

    # Security: Verify the requester is course staff or admin
    session_user_id = _verify_course_staff(assignment_id)

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    all_submissions = Submission.query.filter_by(assignment_id=assignment_id).all()
    subs_by_student = {}
    for sub in all_submissions:
        subs_by_student.setdefault(sub.student_id, []).append(sub)

    enrolled_users = db.session.query(User).join(
        Enrollment, Enrollment.student_id == User.id
    ).filter(Enrollment.course_id == assignment.course_id).all()
    # Matches the frontend's row set: everyone enrolled except the viewer.
    students = [u for u in enrolled_users if u.id != session_user_id]

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["First & Last Name", "Email", "Score", "Graded", "Submitted At (UTC)"])

    for student in students:
        active_sub = next((s for s in subs_by_student.get(student.id, []) if s.active), None)
        writer.writerow([
            student.name,
            student.email_address,
            active_sub.score if active_sub and active_sub.score is not None else "",
            "Yes" if active_sub else "No",
            active_sub.submitted_at.isoformat() if active_sub and active_sub.submitted_at else "",
        ])

    filename = secure_filename(f"{assignment.name}_grades.csv")
    return current_app.response_class(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@submission.route('/delete_submission', methods=["DELETE"])
def delete_submission():
    submission_id = request.args.get("submission_id")

    if not submission_id:
        raise BadRequestError("Missing submission_id")

    require_authenticated()

    submission_to_delete = db.session.get(Submission, submission_id)

    if not submission_to_delete:
        raise NotFoundError("No submission found to delete")

    submission_assignment = db.session.get(Assignment, submission_to_delete.assignment_id)
    if not submission_assignment:
        raise NotFoundError("Assignment not found")

    require_course_role(submission_assignment.course_id, {"instructor"}, "Only instructors can delete submissions")

    try:
        db.session.delete(submission_to_delete)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise InternalProcessingError("Failed to delete submission")

    return jsonify({"message": "Submission successfully deleted"}), 200

@submission.route('/get_submission_status', methods=["GET"])
def get_submission_status():
    requester_id = require_authenticated()

    submission_id = request.args.get("submission_id")
    if not submission_id:
        raise BadRequestError("Missing submission_id")
    try:
        submission_id = str(uuid.UUID(submission_id))
    except (ValueError, TypeError):
        raise BadRequestError("Invalid submission_id")

    row = db.session.query(
        Submission.student_id, Submission.assignment_id, Submission.status
    ).filter_by(id=submission_id).first()
    if not row:
        raise NotFoundError("No submission found")

    if str(requester_id) != str(row.student_id):
        assignment = db.session.get(Assignment, row.assignment_id)
        require_course_role(assignment.course_id, {"instructor", "ta"},
                            "Not authorized to view this submission")

    return jsonify({"submissionID": submission_id, "status": row.status}), 200


@submission.route('/get_submission_details', methods=["GET"])
def get_submission_details():
    '''
    /get_student_by_id gets the submission details from the db
    Requires from the frontend a JSON containing:
    @param submission_id    the submission id
    '''
    id = request.args.get("submission_id")

    if not id:
        raise BadRequestError("Missing submission id")
    
    submission_to_get = db.session.query(Submission).filter_by(id=id).first()

    if not submission_to_get:
        raise NotFoundError("No submission found")

    # Security: Verify the requester owns the submission or is course staff
    _verify_student_owner(str(submission_to_get.student_id), str(submission_to_get.assignment_id))

    assignment = db.session.query(Assignment).filter_by(id=submission_to_get.assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    submission = SubmissionSchema().dump(submission_to_get)
    # Each submitted file as text, for the result page's file tabs. Not a
    # grade field, so it is not redacted while grades are held.
    submission["source_files"] = source_files(
        submission_to_get.file_name, submission_to_get.student_code_file
    )
    submission = _apply_grade_visibility(submission, assignment, session.get("user_id"))
    return jsonify(submission), 200


@submission.route('/rerun_submission_autograder', methods=["POST"])
def rerun_submission_autograder():
    data = request.json or {}
    submission_id = data.get("submission_id")

    if not submission_id:
        raise BadRequestError("Missing submission_id")

    submission_to_rerun = db.session.get(Submission, submission_id)
    if not submission_to_rerun:
        raise NotFoundError("No submission found")

    assignment = db.session.get(Assignment, submission_to_rerun.assignment_id)
    if not assignment:
        raise NotFoundError("Assignment not found")

    requester_id = require_authenticated()

    is_owner = str(submission_to_rerun.student_id) == str(requester_id)
    is_staff = get_user_course_role(requester_id, assignment.course_id) in {"instructor", "ta"}
    if not (is_owner or is_staff):
        raise ForbiddenError("Not authorized to rerun this submission")

    if submission_to_rerun.status in (SUBMISSION_PENDING, SUBMISSION_RUNNING):
        raise ConflictError("This submission is still being graded")

    if (
        not assignment.autograder_image_name
        or not assignment.autograder_image_name.strip()
    ):
        raise BadRequestError("No autograder configured for this assignment")

    student_code = submission_to_rerun.student_code_file
    if isinstance(student_code, memoryview):
        student_code = student_code.tobytes()
    elif isinstance(student_code, str):
        student_code = student_code.encode()

    if not student_code:
        raise BadRequestError("Submission file is not available for rerun")

    filename = secure_filename(submission_to_rerun.file_name or "submission.py")
    current_dir = os.path.dirname(os.path.abspath(__file__))
    assignment_dir = os.path.join(
        current_dir,
        'upload_autograder',
        'runs',
        str(assignment.id),
    )
    rerun_uuid = uuid.uuid4().hex[:8]
    submissions_dir = os.path.join(assignment_dir, "submission", f"rerun_{rerun_uuid}")
    results_dir = os.path.join(
        assignment_dir,
        str(submission_to_rerun.student_id),
        'results',
    )

    os.makedirs(submissions_dir, exist_ok=True)
    os.makedirs(results_dir, exist_ok=True)

    file_path = os.path.join(submissions_dir, filename)
    with open(file_path, "wb") as file:
        file.write(student_code)

    container = None
    timeout = assignment.autograder_timeout or 300
    temp_container_name = f"rerun_submission_{uuid.uuid4().hex[:8]}"
    # A failed submission never became active; once a rerun gives it a grade
    # (including a timeout grade) it can count if it's the student's newest.
    was_failed = submission_to_rerun.status == SUBMISSION_FAILED

    try:
        container = get_docker_client().containers.run(
            image=assignment.autograder_image_name,
            name=temp_container_name,
            detach=True,
            tty=True,
            command="tail -f /dev/null",
            **container_run_kwargs(assignment_language(assignment)),
        )

        container.put_archive("/autograder/submission/", submission_tar(filename, student_code))

        exec_proc = subprocess.run(
            run_autograder_command(temp_container_name),
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        submission_to_rerun.results = json.dumps(_timeout_payload(timeout)).encode()
        submission_to_rerun.score = 0
        submission_to_rerun.execution_time = float(timeout)
        submission_to_rerun.completed = False
        submission_to_rerun.status = SUBMISSION_GRADED
        submission_to_rerun.ai_feedback = None
        if was_failed:
            activate_if_newest(submission_to_rerun)
        db.session.commit()
        if container:
            try:
                container.stop()
                container.remove()
            except Exception:
                pass
        raise SubmissionTimeoutError(
            "Submitted program took too long to run",
            submission_to_rerun.id,
        )
    except Exception:
        if container:
            try:
                container.stop()
                container.remove()
            except Exception:
                pass
        raise InternalProcessingError("Failed to rerun autograder")

    if exec_proc.returncode != 0:
        stderr = getattr(exec_proc, "stderr", b"") or getattr(exec_proc, "output", b"")
        print(f"Error: Autograder rerun failed, details: {stderr.decode(errors='ignore')}")
        if container:
            try:
                container.stop()
                container.remove()
            except Exception:
                pass
        raise InternalProcessingError("Failed to rerun autograder")

    cat_result = container.exec_run("cat /autograder/results/results.json")
    if cat_result.exit_code != 0:
        print(
            "Error: Failed to retrieve rerun results.json, details: "
            f"{cat_result.output.decode(errors='ignore')}"
        )
        if container:
            try:
                container.stop()
                container.remove()
            except Exception:
                pass
        raise InternalProcessingError("Failed to retrieve autograder results")

    results_json_content = cat_result.output.decode()
    if container:
        try:
            container.stop()
            container.remove()
        except Exception:
            pass

    try:
        parsed_results = json.loads(results_json_content)
    except json.JSONDecodeError:
        raise InternalProcessingError("Autograder returned invalid results JSON")

    host_results_json_path = os.path.join(results_dir, f'results_{rerun_uuid}.json')
    with open(host_results_json_path, 'w') as file:
        file.write(results_json_content)

    submission_to_rerun.results = results_json_content.encode()
    submission_to_rerun.score = results_score(parsed_results, default=None)
    try:
        submission_to_rerun.execution_time = float(
            parsed_results.get("execution_time", 0) or 0
        )
    except (TypeError, ValueError):
        submission_to_rerun.execution_time = 0
    submission_to_rerun.completed = True
    submission_to_rerun.status = SUBMISSION_GRADED
    submission_to_rerun.ai_feedback = None
    if was_failed:
        activate_if_newest(submission_to_rerun)
    db.session.commit()

    if getattr(assignment, "ai_feedback_enabled", False):
        app_obj = current_app._get_current_object()
        threading.Thread(
            target=async_get_ai_feedback,
            args=(app_obj, submission_to_rerun.id, file_path, results_json_content),
        ).start()

    rerun_submission_data = _apply_grade_visibility(
        SubmissionSchema().dump(submission_to_rerun), assignment, requester_id
    )
    return jsonify({
        "message": "Autograder rerun completed",
        "results_path": host_results_json_path,
        "submission": rerun_submission_data,
    }), 200


@submission.route('/get_active_submission', methods=["GET"])
def get_active_submission():
    '''

    '''     
    student = request.args.get("student_id")
    assignment = request.args.get("assignment_id")

    if not assignment or not student:
      raise BadRequestError("not sufficient details")

    _verify_student_owner(student, assignment)

    assignment_obj = db.session.query(Assignment).filter_by(id=assignment).first()
    if not assignment_obj:
        raise NotFoundError("Assignment not found")

    submission = db.session.query(Submission).filter_by(assignment_id=assignment, student_id=student, active=True).first()

    if not submission:
        return jsonify({"message": "No active submission found", "data": None}), 200

    details = SubmissionSchema().dump(submission)
    details = _apply_grade_visibility(details, assignment_obj, session.get("user_id"))

    return jsonify(details), 200


@submission.route('/activate_submission', methods=["POST"])
def activate_submission():
    '''
    Activates a submission and deactivates any currently active submission for the same assignment and student.
    Requires from the frontend a JSON containing:
    @param submission_id    the id of the submission to activate
    @param student_id       the id of the student
    @param assignment_id    the id of the assignment
    '''
    data = request.json
    submission_id = data.get('submission_id')
    student_id = data.get('student_id')
    assignment_id = data.get('assignment_id')

    if not submission_id or not student_id or not assignment_id:
        raise BadRequestError("Missing submission_id, student_id, or assignment_id")

    _verify_student_owner(student_id, assignment_id)

    submission_to_activate = db.session.get(Submission, submission_id)
    if not submission_to_activate:
        raise NotFoundError("No submission found")
    if (
        str(submission_to_activate.student_id) != str(student_id)
        or str(submission_to_activate.assignment_id) != str(assignment_id)
    ):
        raise ForbiddenError("Submission does not belong to the given student and assignment")
    if submission_to_activate.status != SUBMISSION_GRADED:
        raise ConflictError("Only graded submissions can be activated")

    try:
        lock_student_submissions(student_id, assignment_id)

        # Deactivate the current active submission for the same assignment and student
        old = db.session.query(Submission).filter_by(student_id=student_id, assignment_id=assignment_id, active=True)
        if old:
            old.update({'active': False})

        # Activate the specified submission
        db.session.query(Submission).filter_by(id=submission_id).update({'active': True})
        db.session.commit()
        
        return jsonify({"message": "Submission activated successfully"}), 200
    except Exception as e:
        db.session.rollback()
        raise InternalProcessingError("Failed to activate submission")


@submission.route('/test_autograder_submission', methods=["POST"])
def test_autograder_submission():
    if "submission_file" not in request.files or "autograder_zip" not in request.files:
        raise BadRequestError("Missing required files: submission_file and autograder_zip")

    submission_file = request.files["submission_file"]
    autograder_zip = request.files["autograder_zip"]

    if not submission_file.filename or not autograder_zip.filename:
        raise BadRequestError("Invalid filenames")

    # The dry run builds and executes the uploaded autograder, so it is staff-only.
    # The configure page sends assignment_id; the create-assignment page has no
    # assignment yet and sends course_id.
    require_authenticated()

    assignment_id = request.form.get("assignment_id")
    course_id = request.form.get("course_id")
    # The create-assignment page has no assignment yet, so it sends the language.
    dry_run_language = normalize_language(request.form.get("language"))
    if assignment_id:
        assignment_for_auth = db.session.query(Assignment).filter_by(id=assignment_id).first()
        if not assignment_for_auth:
            raise NotFoundError("Assignment not found")
        course_id = assignment_for_auth.course_id
        dry_run_language = assignment_language(assignment_for_auth)
    elif not course_id:
        raise BadRequestError("Missing assignment_id or course_id")

    require_course_role(course_id, {"instructor", "ta"}, "Only instructors or TAs can test an autograder")

    temp_id = str(uuid.uuid4())
    current_dir = os.path.dirname(os.path.abspath(__file__))
    temp_dir = os.path.join(current_dir, 'temp_autograder', temp_id)
    os.makedirs(temp_dir, exist_ok=True)

    # Save files
    submission_path = os.path.join(temp_dir, secure_filename(submission_file.filename))
    autograder_path = os.path.join(temp_dir, secure_filename(autograder_zip.filename))
    submission_file.save(submission_path)
    autograder_zip.save(autograder_path)

    # Write Dockerfile
    dockerfile_content = autograder_dockerfile(os.path.basename(autograder_path))
    with open(os.path.join(temp_dir, 'Dockerfile'), 'w') as f:
        f.write(dockerfile_content)

    image_tag = f"test-autograder:{temp_id}"

    try:
        # Build image
        get_docker_client().images.build(path=temp_dir, tag=image_tag)

        # Start container
        container = get_docker_client().containers.run(
            image_tag, detach=True, tty=True, command="tail -f /dev/null",
            **container_run_kwargs(dry_run_language),
        )

        # Copy submission (a .zip goes in with its extracted files)
        with open(submission_path, "rb") as f:
            container.put_archive(
                "/autograder/submission/",
                submission_tar(os.path.basename(submission_path), f.read()),
            )

        # Run grading
        exec_proc = container.exec_run(["sh", "-c", RUN_AUTOGRADER_AS_NOBODY])

        if exec_proc.exit_code != 0:
            raise InternalProcessingError("Autograder run failed")

        # Get results
        cat_result = container.exec_run("cat /autograder/results/results.json")
        if cat_result.exit_code != 0:
            raise InternalProcessingError("Failed to retrieve results.json")

        result_data = cat_result.output.decode()
        result_json = json.loads(result_data)

    finally:
        # Cleanup container and image
        try:
            if 'container' in locals():
                container.stop()
                container.remove()
            get_docker_client().images.remove(image=image_tag, force=True)
        except Exception as cleanup_err:
            print(f"Cleanup error: {cleanup_err}")

        # Remove temp dir
        shutil.rmtree(temp_dir, ignore_errors=True)

    return jsonify({
        "message": "Dry run successful",
        "results": result_json,
        "score": results_score(result_json, default=None),
        "active": result_json.get("active")
    }), 200
