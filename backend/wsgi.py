"""The WSGI entry point.

The production server, with its single web worker, comes with the packaging (PLAN 1.1).
"""

from app import create_app

app = create_app()
