import uuid
from flask import Blueprint, request, jsonify
from sqlalchemy import func
from api import db
from api.models import (
    Assignment,
    AssignmentExtension,
    Submission,
    RegradeRequest,
    Course,
    Enrollment,
    cleanup_assignment_container,
    cleanup_assignment_directories,
)
from routes.submission import discard_container_lock, assignment_container_lock
from api.schemas import AssignmentSchema, CourseSchema, AssignmentExtensionSchema
from util.errors import NotFoundError, BadRequestError, InternalProcessingError, ConflictError, ForbiddenError
from util.auth import require_authenticated, require_course_role, get_user_global_role
from util.submission_files import normalize_submission_files
from util.workspace import normalize_starter_files
from util.languages import normalize_language
from ai_feedback.settings import (
    serialize_assignment_ai_settings,
    enforce_assignment_vertex_access,
    split_ai_settings_payload,
    update_assignment_ai_settings,
)

assignment = Blueprint('assignment', __name__)
MAX_ASSIGNMENT_DESCRIPTION_LENGTH = 20000


def _normalize_assignment_description(data):
    if "description" not in data:
        return

    description = data.get("description")
    if description is None:
        data["description"] = None
        return

    description = str(description).strip()
    if len(description) > MAX_ASSIGNMENT_DESCRIPTION_LENGTH:
        raise BadRequestError("Assignment description is too long")

    data["description"] = description or None

@assignment.route('/update_assignment', methods=["PUT"])
def update_assignment():
    '''
    /update_assignment updates the assignment in the database
    Requires from the frontend a JSON containing:
    @param assignment_id    the id of the assignment
    @param name             the name of the assignment
    @param course_id        the id of the course
    '''
    data = request.json or {}
    required_fields = ["assignment_id", "name", "course_id"]

    if not all(field in data for field in required_fields):
        raise BadRequestError("Missing required fields")

    _normalize_assignment_description(data)

    assignment_id = data["assignment_id"]
    assignment_name = data["name"]
    course_id = data["course_id"]

    user_id, _ = require_course_role(course_id, {"instructor", "ta"}, "Only instructors or TAs can update assignments")

    # Check for name conflict in the same course
    existing_assignment = db.session.query(Assignment).filter(
        Assignment.course_id == course_id,
        Assignment.name == assignment_name,
        Assignment.id != assignment_id
    ).first()

    if existing_assignment:
        raise BadRequestError("An assignment with this name already exists")

    del data["assignment_id"]
    # hold_grades is fixed at creation time; grades_published/grades_published_at are
    # only ever set via /publish_grades (which also stamps the timestamp correctly).
    for locked_field in ("hold_grades", "grades_published", "grades_published_at", "container_id", "autograder_image_name"):
        data.pop(locked_field, None)
    assignment_data, ai_settings_data = split_ai_settings_payload(data)

    assignment_obj = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment_obj:
        raise NotFoundError("Assignment not found")

    if "submission_files" in assignment_data:
        assignment_data["submission_files"] = normalize_submission_files(assignment_data["submission_files"])
    if "starter_files" in assignment_data:
        assignment_data["starter_files"] = normalize_starter_files(assignment_data["starter_files"])
    if "language" in assignment_data:
        assignment_data["language"] = normalize_language(assignment_data["language"])

    # Validate that at least one submission method is enabled
    allow_upload = data.get("allow_file_upload")
    enable_editor = data.get("enable_code_editor")
    if allow_upload is not None and enable_editor is not None:
        if not allow_upload and not enable_editor:
            raise BadRequestError("At least one submission method (file upload or code editor) must be enabled")
    elif allow_upload is not None:
        if not allow_upload and not getattr(assignment_obj, 'enable_code_editor', False):
            raise BadRequestError("At least one submission method (file upload or code editor) must be enabled")
    elif enable_editor is not None:
        if not enable_editor and not getattr(assignment_obj, 'allow_file_upload', True):
            raise BadRequestError("At least one submission method (file upload or code editor) must be enabled")

    if ai_settings_data:
        course_obj = db.session.query(Course).filter_by(id=assignment_obj.course_id).first()
        enforce_assignment_vertex_access(assignment_obj, course_obj, ai_settings_data, user_id)
        try:
            update_assignment_ai_settings(assignment_obj, ai_settings_data)
        except ValueError as e:
            raise BadRequestError(str(e))

    for name, val in assignment_data.items():
        if hasattr(Assignment, name):
            setattr(assignment_obj, name, val)

    try:
        db.session.commit()
        return jsonify({"message": "Assignment updated successfully"}), 200
    except (BadRequestError, NotFoundError) as e:
        raise e
    except Exception:
        db.session.rollback()
        raise InternalProcessingError("Failed to update assignment")
        
@assignment.route('/get_assignment', methods=["GET"])
def get_assignment():
    '''
    /get_assignment gets the assignment from the database
    Requires from the frontend a JSON containing:
    @param assignment_id    the id of the assignment
    '''
    assignment_id = request.args.get("assignment_id")
    if not assignment_id:
        raise BadRequestError("Missing assignment_id")

    require_authenticated()

    assignment_obj = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment_obj:
        raise NotFoundError("Assignment not found")

    require_course_role(assignment_obj.course_id, {"instructor", "ta", "student"}, "You are not enrolled in this course")

    result = AssignmentSchema().dump(assignment_obj, many=False)
    result.update(serialize_assignment_ai_settings(assignment_obj))
    return jsonify(result), 200


@assignment.route('/create_assignment', methods=["POST"])
def create_assignment():
    '''
    /create_assignment creates an assignment and generates an assignment
    id in the database
    Requires from the frontend a JSON containing:
    @param name         the name of the assignment
    @param course_id    id of the course
    '''
    assignment_data = request.json or {}

    assignment_name = assignment_data.get("name")
    course_id = assignment_data.get("course_id")

    if not assignment_name or not course_id:
        raise BadRequestError("Missing assignment name or course ID")

    _normalize_assignment_description(assignment_data)

    user_id, _ = require_course_role(course_id, {"instructor", "ta"}, "Only instructors or TAs can create assignments")

    try:
    # Check if assignment already exists for the course
        existing_assignment = db.session.query(Assignment).filter_by(course_id=course_id, name=assignment_name).one_or_none()
        if existing_assignment:
            raise BadRequestError("An assignment with this name already exists")

        assignment_id = str(uuid.uuid4())
        assignment_data["id"] = assignment_id
        # not creating a container yet
        assignment_data["container_id"] = None

        # Validate that at least one submission method is enabled
        allow_upload = assignment_data.get("allow_file_upload", True)
        enable_editor = assignment_data.get("enable_code_editor", False)
        if not allow_upload and not enable_editor:
            raise BadRequestError("At least one submission method (file upload or code editor) must be enabled")

        assignment_data, ai_settings_data = split_ai_settings_payload(assignment_data)
        assignment_data["submission_files"] = normalize_submission_files(assignment_data.get("submission_files"))
        assignment_data["starter_files"] = normalize_starter_files(assignment_data.get("starter_files"))
        assignment_data["language"] = normalize_language(assignment_data.get("language"))

        valid_assignment_data = {k: v for k, v in assignment_data.items() if v is not None or isinstance(v, bool)}

        new_assignment = Assignment(**valid_assignment_data)
        if ai_settings_data:
            course_obj = db.session.query(Course).filter_by(id=course_id).first()
            enforce_assignment_vertex_access(new_assignment, course_obj, ai_settings_data, user_id)
            try:
                update_assignment_ai_settings(new_assignment, ai_settings_data)
            except ValueError as e:
                raise BadRequestError(str(e))

        db.session.add(new_assignment)
        db.session.commit()
        
        # Fetch created assignment to return response
        created_assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
        if not created_assignment:
            raise InternalProcessingError("Assignment creation failed")  # Handle edge case

        result = AssignmentSchema().dump(created_assignment)
        return jsonify(result), 200
    except (BadRequestError, NotFoundError, ForbiddenError) as e:
        raise e
    except Exception as e:
        db.session.rollback()
        raise InternalProcessingError("Failed to create assignment")

@assignment.route('/duplicate_assignment', methods=["POST", "GET"])
def duplicate_assignment():
    '''
    /duplicate_assignment duplicates an existing assignment with a new name
    Requires from the frontend a JSON containing:
    @param oldAssignmentId         id of the old assignment
    @param newAssignmentTitle      name of the new assignment
    @param currentCourseId         id of the current course
    '''

    data = request.json
    required_fields = ["oldAssignmentId", "newAssignmentTitle", "currentCourseId"]

    if not all(field in data for field in required_fields):
        raise BadRequestError("Missing required fields")
    
    old_assignment_id = data["oldAssignmentId"]
    new_name = data["newAssignmentTitle"]
    current_course_id = data["currentCourseId"]

    require_course_role(current_course_id, {"instructor", "ta"}, "Only instructors or TAs can duplicate assignments")

    try:
        old_assignment = db.session.query(Assignment).filter_by(id=old_assignment_id).one_or_none()
        if old_assignment is None:
            raise NotFoundError("Old assignment not found")

        course_assignment = db.session.query(Assignment).filter_by(
            course_id=current_course_id,
            name=new_name
        ).one_or_none()

        if course_assignment is not None:
            raise NotFoundError("An assignment with this name already exists in this course")

        new_assignment_id = str(uuid.uuid4())
        old_assignment_data = AssignmentSchema().dump(old_assignment)
        old_assignment_data['id'] = new_assignment_id
        old_assignment_data['name'] = new_name
        old_assignment_data['course_id'] = current_course_id
        old_assignment_data['container_id'] = None
        # grades_published(_at) reflect released state for the old assignment's own
        # submissions, not a setting to carry forward — the duplicate has none yet.
        old_assignment_data['grades_published'] = False
        old_assignment_data['grades_published_at'] = None

        new_assignment = Assignment(**old_assignment_data)
        db.session.add(new_assignment)
        db.session.commit()

        new_assignment_data = AssignmentSchema().dump(new_assignment)
        return jsonify(new_assignment_data), 200
    
    except (BadRequestError, NotFoundError) as e:
        raise e
    except Exception as e:
        db.session.rollback()
        raise InternalProcessingError("Failed to duplicate assignment")

@assignment.route('/delete_assignment', methods=["DELETE"])
def delete_assignment():
    assignment_id = request.args.get("assignment_id")

    if not assignment_id:
        raise BadRequestError("Missing assignment ID")

    # Authenticate before DB lookup — unauthenticated callers get 401, not 404.
    require_authenticated()

    assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment:
        raise NotFoundError("Assignment not found")

    require_course_role(assignment.course_id, {"instructor"}, "Only instructors can delete assignments")

    deleted_assignment_id = assignment.id
    container_id = assignment.container_id

    try:
        #delete regrade requests and submissions first
        submissions = db.session.query(Submission).filter(Submission.assignment_id == assignment_id).all()
        if submissions:
            for submission in submissions:
                db.session.query(RegradeRequest).filter_by(submission_id = submission.id).delete(synchronize_session=False)
                db.session.delete(submission)
            db.session.commit()

        #delete assignment
        db.session.delete(assignment)
        db.session.commit()

    except Exception:
        db.session.rollback()
        raise InternalProcessingError("Failed to delete assignment")

    with assignment_container_lock(deleted_assignment_id):
        cleanup_assignment_container(container_id, deleted_assignment_id)
        cleanup_assignment_directories(deleted_assignment_id)
    discard_container_lock(deleted_assignment_id)

    return jsonify({"message": "Assignment deleted successfully"}), 200


@assignment.route('/delete_submissions', methods=["DELETE"])
def delete_submissions():
    assignment_id = request.args.get("assignment_id")

    if not assignment_id:
        raise BadRequestError("Missing assignment ID")

    # Authenticate before DB lookup — unauthenticated callers get 401, not 404.
    require_authenticated()

    assignment_for_auth = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not assignment_for_auth:
        raise NotFoundError("Assignment not found")

    require_course_role(assignment_for_auth.course_id, {"instructor"}, "Only instructors can delete all submissions")

    # Fetch all submissions for this assignment
    related_submissions = db.session.query(Submission).filter_by(assignment_id=assignment_id).all()
    if not related_submissions:
        raise NotFoundError("No submissions found for this assignment")

    try:
        for submission in related_submissions:
            # Delete all regrade requests for this submission
            db.session.query(RegradeRequest).filter_by(submission_id=submission.id).delete(synchronize_session=False)
            # Delete the submission itself
            db.session.delete(submission)
        db.session.commit()
        return jsonify("Submissions deleted successfully"), 200
    except Exception:
        db.session.rollback()
        raise InternalProcessingError("Failed to delete submissions")


@assignment.route('/create_extension', methods=["POST", "GET"])
def create_extension():
    data = request.json
    required_fields = ["assignment_id", "student_id"]

    if not all(field in data for field in required_fields):
        raise BadRequestError("Missing required fields")
    
    assignment_id = data["assignment_id"]
    student_id = data["student_id"]

    # Authenticate before DB lookup — unauthenticated callers get 401, not 404.
    require_authenticated()

    extension_assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not extension_assignment:
        raise NotFoundError("Assignment not found")

    require_course_role(extension_assignment.course_id, {"instructor", "ta"}, "Only instructors or TAs can manage extensions")

    # Check if there are any extensions for this assignment and student
    related_extension = db.session.query(AssignmentExtension).filter_by(assignment_id=assignment_id, student_id=student_id).first()
    if related_extension:
        db.session.delete(related_extension)
        db.session.commit()

    extension_id = str(uuid.uuid4())
    release_date_extension = data['release_date_extension']
    due_date_extension = data['due_date_extension']
    late_due_date_extension = data['late_due_date_extension']

    extension_data = {
        "id": extension_id,
        "assignment_id": assignment_id,
        "student_id": student_id,
        "release_date_extension": release_date_extension,
        "due_date_extension": due_date_extension,
        "late_due_date_extension": late_due_date_extension
    }
    try:
        db.session.add(AssignmentExtension(**extension_data))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise InternalProcessingError("Failed to create extension")
    newExtension = db.session.query(AssignmentExtension).filter_by(id=extension_id).first()
    newExtension = AssignmentExtensionSchema().dump(newExtension, many=False)
    return jsonify(newExtension)

@assignment.route('/get_extension', methods=["GET"])
def get_extension():
    assignment_id = request.args.get("assignment_id")
    student_id = request.args.get("student_id")
    
    if not assignment_id or not student_id:
        raise BadRequestError("Missing assignment_id or student_id")

    # Students read their own extension; staff read any student's.
    user_id = require_authenticated()
    if str(user_id) != str(student_id):
        extension_assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
        if not extension_assignment:
            raise NotFoundError("Assignment not found")
        require_course_role(extension_assignment.course_id, {"instructor", "ta"}, "Only instructors or TAs can view other students' extensions")

    try:
        extension = db.session.query(AssignmentExtension).filter_by(
            assignment_id=assignment_id, 
            student_id=student_id
        ).first()

        if extension is None:
            # Return a safe default instead of a 404 error
            extension_data = {
                "id": None,
                "assignment_id": assignment_id,
                "student_id": student_id,
                "release_date_extension": None,
                "due_date_extension": None,
                "late_due_date_extension": None
            }
        else:
            extension_data = AssignmentExtensionSchema().dump(extension)

        return jsonify(extension_data), 200

    except Exception:
        raise InternalProcessingError("Failed to fetch extension")

@assignment.route('/get_assignment_extensions', methods=["GET"])
def get_assignment_extensions():
    assignment_id = request.args.get("assignment_id")
    if not assignment_id:
        raise BadRequestError("Missing assignment_id")

    require_authenticated()

    extension_assignment = db.session.query(Assignment).filter_by(id=assignment_id).first()
    if not extension_assignment:
        raise NotFoundError("Assignment not found")
    require_course_role(extension_assignment.course_id, {"instructor", "ta"}, "Only instructors or TAs can view extensions")

    # Fetch extension for this assignment and student
    extensions = db.session.query(AssignmentExtension).filter_by(assignment_id=assignment_id)

    extensions = AssignmentExtensionSchema().dump(extensions, many=True)
    return jsonify(extensions)
    
@assignment.route('/delete_extension', methods=["DELETE"])
def delete_extension():
    extension_id = request.args.get("extension_id")
    if not extension_id:
        raise BadRequestError("Missing extension_id")

    # Authenticate before DB lookup — unauthenticated callers get 401, not 404.
    require_authenticated()

    extension = db.session.query(AssignmentExtension).filter_by(id=extension_id).first()
    if not extension:
        raise NotFoundError("Extension not found")

    extension_assignment = db.session.query(Assignment).filter_by(id=extension.assignment_id).first()
    if not extension_assignment:
        raise NotFoundError("Assignment not found")

    require_course_role(extension_assignment.course_id, {"instructor", "ta"}, "Only instructors or TAs can manage extensions")

    try:
        db.session.delete(extension)
        db.session.commit()

        return jsonify({"message": "Extension deleted successfully"}), 200
    except Exception:
        db.session.rollback()
        raise InternalProcessingError("Failed to delete extension")

@assignment.route('/courses', methods=["GET"])
def get_courses():
    '''
    /courses lists the courses the caller teaches (instructor or TA), used to
    pick a target course when duplicating an assignment. An admin who passes
    no instructor_id gets every course. instructor_id is otherwise ignored:
    the list always comes from the caller's own enrollments.
    '''
    user_id = require_authenticated()
    if not request.args.get("instructor_id") and get_user_global_role(user_id) == "admin":
        courses = db.session.query(Course).all()
    else:
        courses = (
            db.session.query(Course)
            .join(Enrollment, Enrollment.course_id == Course.id)
            .filter(Enrollment.student_id == user_id, func.lower(Enrollment.role).in_(["instructor", "ta"]))
            .all()
        )
    
    courses_data = CourseSchema().dump(courses, many=True)
    return jsonify(courses_data)
