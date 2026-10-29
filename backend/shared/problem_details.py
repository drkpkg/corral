"""
RFC 7807 problem+json errors, for every response the API sends that is not a success.

Lifted from OSaaS (`shared/problem_details.py`, ADR 0003). The difference: OSaaS registered the
handler per blueprint and left older routes on `{"error": ...}`. Here it is app-wide from the
start, including Flask's own 404/405/500, so no client ever parses two error shapes.
"""

from typing import Any

from flask import jsonify
from werkzeug.exceptions import HTTPException

PROBLEM_JSON = "application/problem+json"


class ProblemDetailError(Exception):
    """An HTTP error with a problem+json body. Raise it from any view."""

    def __init__(self, status: int, title: str, detail: str | None = None,
                 type_: str = "about:blank", **extra: Any):
        super().__init__(title)
        self.status = status
        self.title = title
        self.detail = detail
        self.type_ = type_
        self.extra = extra

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"type": self.type_, "title": self.title, "status": self.status}
        if self.detail:
            body["detail"] = self.detail
        body.update(self.extra)
        return body


def problem_response(error: ProblemDetailError):
    response = jsonify(error.to_dict())
    response.status_code = error.status
    response.content_type = PROBLEM_JSON
    return response


def register_problem_details(app) -> None:
    @app.errorhandler(ProblemDetailError)
    def _problem(error: ProblemDetailError):
        return problem_response(error)

    @app.errorhandler(HTTPException)
    def _http(error: HTTPException):
        return problem_response(ProblemDetailError(error.code or 500, error.name))

    @app.errorhandler(Exception)
    def _unhandled(error: Exception):
        # The detail is never the exception text: errors may carry secrets, and a broadcast or
        # returned error is redacted (CLAUDE.md). The log keeps the traceback.
        app.logger.exception("unhandled error")
        return problem_response(ProblemDetailError(500, "Internal Server Error"))
