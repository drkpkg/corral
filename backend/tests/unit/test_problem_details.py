from flask import Flask

from shared.problem_details import ProblemDetailError, register_problem_details


def _app():
    app = Flask(__name__)
    register_problem_details(app)

    @app.get("/conflict")
    def conflict():
        raise ProblemDetailError(409, "Operation in progress", detail="stack shop is busy",
                                 stack="shop")

    @app.get("/boom")
    def boom():
        raise RuntimeError("password=hunter2 leaked into an exception")

    return app


def test_a_raised_problem_is_problem_json():
    response = _app().test_client().get("/conflict")
    assert response.status_code == 409
    assert response.content_type == "application/problem+json"
    assert response.get_json() == {
        "type": "about:blank", "title": "Operation in progress", "status": 409,
        "detail": "stack shop is busy", "stack": "shop",
    }


def test_flask_own_errors_are_problem_json_too():
    response = _app().test_client().get("/nope")
    assert response.status_code == 404
    assert response.content_type == "application/problem+json"
    assert response.get_json()["title"] == "Not Found"


def test_an_unhandled_error_never_returns_its_text():
    response = _app().test_client().get("/boom")
    assert response.status_code == 500
    assert "hunter2" not in response.get_data(as_text=True)
