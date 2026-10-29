"""The panel is served by the API's own process: the build, its fallback, and its headers."""

import pytest
from flask import Flask
from panel import CSP, TERMINAL_CSP, register_panel

from shared.problem_details import register_problem_details


@pytest.fixture
def built(tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><corral-root></corral-root>")
    (tmp_path / "main-ABC123.js").write_text("console.log('panel')")
    (tmp_path / "terminal").mkdir()
    (tmp_path / "terminal" / "index.html").write_text("<!doctype html><main id=screen>")
    (tmp_path / "terminal" / "terminal.js").write_text("new Terminal()")
    (tmp_path / "vga" / "spice").mkdir(parents=True)
    (tmp_path / "vga" / "index.html").write_text("<!doctype html><main id=screen>")
    (tmp_path / "vga" / "spice" / "main.js").write_text("export {}")
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "font.woff2").write_bytes(b"\0font")
    return tmp_path


def client_for(dist):
    app = Flask(__name__)
    register_problem_details(app)
    register_panel(app, dist)

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok"}

    return app.test_client()


def test_a_route_of_the_page_gets_index_html_never_cached(built):
    for path in ("/", "/stacks/shop", "/operations/7"):
        response = client_for(built).get(path)
        assert response.status_code == 200
        assert b"corral-root" in response.data
        assert response.headers["Cache-Control"] == "no-cache"
        assert response.headers["Content-Security-Policy"] == CSP


def test_hashed_files_are_served_and_cached(built):
    response = client_for(built).get("/main-ABC123.js")
    assert response.status_code == 200 and b"panel" in response.data
    assert "max-age=31536000" in response.headers["Cache-Control"]
    assert client_for(built).get("/media/font.woff2").data == b"\0font"


def test_the_policy_allows_no_inline_script_or_style():
    assert "'unsafe-inline'" not in CSP and "'unsafe-eval'" not in CSP
    assert "script-src 'self'" in CSP and "style-src 'self'" in CSP
    assert "frame-ancestors 'none'" in CSP


def test_the_policy_lets_index_html_set_its_base():
    # Without it a deep route (/stacks/new) loads its assets from /stacks/ and stays blank.
    assert "base-uri 'self'" in CSP and "base-uri 'self'" in TERMINAL_CSP


def test_api_paths_are_never_the_page(built):
    client = client_for(built)
    assert client.get("/api/v1/health").get_json() == {"status": "ok"}
    response = client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.content_type == "application/problem+json"


def test_a_path_cannot_climb_out_of_the_build(built, tmp_path_factory):
    secret = built.parent / "secret.txt"
    secret.write_text("not for you")
    response = client_for(built).get("/../secret.txt")
    assert b"not for you" not in response.data


def test_without_a_build_the_api_still_answers(tmp_path):
    client = client_for(tmp_path / "missing")
    response = client.get("/")
    assert response.status_code == 404
    assert response.get_json()["title"] == "The panel is not built"
    assert client.get("/api/v1/health").status_code == 200


def test_only_the_terminal_and_console_pages_allow_inline_styles(built):
    client = client_for(built)
    for path in ("/terminal/", "/terminal", "/terminal/terminal.js", "/vga/", "/vga",
                 "/vga/spice/main.js"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["Content-Security-Policy"] == TERMINAL_CSP
        assert "style-src 'self' 'unsafe-inline'" in TERMINAL_CSP
        assert "script-src 'self';" in TERMINAL_CSP           # scripts stay strict
        assert response.headers["Cache-Control"] == "no-cache"   # its names carry no hash
    assert client.get("/stacks").headers["Content-Security-Policy"] == CSP
    assert client.get("/terminal/nope.js").status_code == 404   # no SPA fallback here
    assert client.get("/vga/nope.js").status_code == 404
    assert client.get("/vgax").headers["Content-Security-Policy"] == CSP
