"""Websocket routes (flask-sock on simple-websocket, which runs on gunicorn's threads): the
terminal and the graphical console (ADR 0015), and the live monitor and events (ADR 0016)."""

from flask_sock import Sock

sock = Sock()
# spice-html5 opens its socket with the subprotocol "binary" and a browser drops a connection
# whose answer does not name it. The server names it only when the client asks for it.
SERVER_OPTIONS = {"subprotocols": ["binary"]}
