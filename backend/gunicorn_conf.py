"""
The production server (ADR 0003, ADR 0010): one worker, TLS on CORRAL_LISTEN.

One worker on purpose. Socket.IO (PLAN 5.1) needs every connection on the same process, and with
two workers OSaaS saw 0 of 6 connections succeed. Threads give the concurrency instead.
Run: gunicorn -c gunicorn_conf.py wsgi:app
"""

import os

bind = os.environ.get("CORRAL_LISTEN", "127.0.0.1:7443")
workers = 1
worker_class = "gthread"
threads = 32     # an open terminal or monitor holds one (ADR 0015, ADR 0016)
timeout = 120
certfile = os.environ.get("CORRAL_TLS_CERT") or None
keyfile = os.environ.get("CORRAL_TLS_KEY") or None
accesslog = "-"
errorlog = "-"
# Never log bodies or query strings that could carry a secret; the request line is enough.
access_log_format = '%(h)s "%(m)s %(U)s" %(s)s %(B)s %(M)sms'

if os.environ.get("CORRAL_ENV") == "production" and not (certfile and keyfile):
    raise SystemExit("CORRAL_TLS_CERT and CORRAL_TLS_KEY are required in production: the "
                     "sign-in form carries a password (ADR 0010)")
