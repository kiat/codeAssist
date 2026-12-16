from flask import current_app, jsonify
from werkzeug.exceptions import RequestEntityTooLarge

class BadRequestError(Exception):
    status_code = 400
    def __init__(self, message="Bad request"):
        super().__init__(message)

class InternalProcessingError(Exception):
    status_code = 500
    def __init__(self, message="Internal processing error"):
        super().__init__(message)

class ServerTimeoutError(Exception):
    status_code = 504
    def __init__(self, message="Server timeout error"):
        super().__init__(message)

# subclass of ServerTimeoutError specific for submission timeouts
class SubmissionTimeoutError(ServerTimeoutError):
    def __init__(self, message="Submission timeout error", submission_id=None):
        super().__init__(message)
        self.submission_id = submission_id

class ConflictError(Exception):
    status_code = 409
    def __init__(self, message="Conflict error"):
        super().__init__(message)

class NotFoundError(Exception):
    status_code = 404
    def __init__(self, message="Not found error"):
        super().__init__(message)

class ForbiddenError(Exception):
    status_code = 403
    def __init__(self, message="Forbidden error"):
        super().__init__(message)

class UnauthorizedError(Exception):
    status_code = 401
    def __init__(self, message="Not authenticated"):
        super().__init__(message)

class TooManyRequestsError(Exception):
    status_code = 429
    def __init__(self, message="Too many requests"):
        super().__init__(message)


def register_error_handlers(app):
    @app.errorhandler(BadRequestError)
    def handle_bad_request(error):
        return jsonify({"message": str(error)}), error.status_code

    @app.errorhandler(InternalProcessingError)
    def handle_file_processing_error(error):
        return jsonify({"message": str(error)}), error.status_code
    
    @app.errorhandler(ServerTimeoutError)
    def handle_server_timeout_error(error):
        return jsonify({"message": str(error)}), error.status_code
    
    @app.errorhandler(SubmissionTimeoutError)
    def handle_submission_timeout_error(error):
        return (
            jsonify({
                "message": str(error),
                "submission_id": getattr(error, "submission_id", None)
            }),
            error.status_code
        )
    
    @app.errorhandler(ConflictError)
    def handle_conflict_error(error):
        return jsonify({"message": str(error)}), error.status_code

    @app.errorhandler(NotFoundError)
    def handle_not_found_error(error):
        return jsonify({"message": str(error)}), error.status_code
        
    @app.errorhandler(ForbiddenError)
    def handle_forbidden_error(error):
        return jsonify({"message": str(error)}), error.status_code

    @app.errorhandler(UnauthorizedError)
    def handle_unauthorized_error(error):
        return jsonify({"message": str(error)}), error.status_code

    @app.errorhandler(TooManyRequestsError)
    def handle_too_many_requests(error):
        return jsonify({"message": str(error)}), error.status_code

    # Raised by Flask when a request is over MAX_CONTENT_LENGTH.
    @app.errorhandler(RequestEntityTooLarge)
    def handle_request_too_large(error):
        limit = current_app.config.get("MAX_CONTENT_LENGTH")
        message = "Upload is too large"
        if limit:
            message += f" (limit {limit // (1024 * 1024)} MB)"
        return jsonify({"message": message}), 413
