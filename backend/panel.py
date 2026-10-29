"""
The panel (ADR 0003): the Angular build in frontend/dist/browser, served by the same process and
origin as the API, so the session cookie, CSRF and Origin checks need nothing extra (ADR 0011).

* Any path that is not /api/... and is not a file of the build gets index.html: the router
  in the page resolves it.
* The page runs under a Content Security Policy with no inline script or style. Component
  styles are not used (make check-design-tokens), and the build inlines nothing.
* index.html sets <base href="/">, so its relative asset names load from the root on a deep
  route such as /stacks/new. The policy's base-uri must allow it: with 'none' the browser
  ignores the tag and fetches /stacks/main.js, which is index.html, and the page stays blank.
* index.html is never cached, so a new build is picked up on the next load. The other files
  carry a content hash in their name and are cached for a year.
"""

import pathlib

from flask import Flask, send_from_directory

from shared.problem_details import ProblemDetailError

DIST = pathlib.Path(__file__).resolve().parent.parent / "frontend" / "dist" / "browser"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'none'")
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
# The terminal and the graphical console are documents of their own (ADR 0015): xterm.js and
# spice-html5 write inline styles, so these pages alone allow them. Scripts stay 'self' only,
# and the panel's own pages keep CSP above.
DOCUMENTS = ("terminal", "vga")
TERMINAL_CSP = CSP.replace("style-src 'self'", "style-src 'self' 'unsafe-inline'")


def register_panel(app: Flask, dist: pathlib.Path = DIST) -> None:
    def page(path: str = ""):
        if path == "api" or path.startswith("api/"):
            raise ProblemDetailError(404, "Not Found")
        if not (dist / "index.html").is_file():
            raise ProblemDetailError(404, "The panel is not built",
                                     "Build it with `make build-frontend`; the API works "
                                     "without it.")
        document = next((d for d in DOCUMENTS if path == d or path.startswith(d + "/")), None)
        if document and path.rstrip("/") == document:
            path = f"{document}/index.html"
        target = (dist / path).resolve() if path else None
        if target is not None and target.is_file() and dist.resolve() in target.parents:
            hashed = not document and path != "favicon.svg"
            response = send_from_directory(dist, path, max_age=31536000 if hashed else 0)
            if not hashed:
                response.headers["Cache-Control"] = "no-cache"
        elif document:
            raise ProblemDetailError(404, "Not Found")
        else:
            response = send_from_directory(dist, "index.html", max_age=0)
            response.headers["Cache-Control"] = "no-cache"
        response.headers.update(HEADERS)
        if document:
            response.headers["Content-Security-Policy"] = TERMINAL_CSP
        return response

    app.add_url_rule("/", "panel", page, methods=["GET"])
    app.add_url_rule("/<path:path>", "panel_path", page, methods=["GET"])
