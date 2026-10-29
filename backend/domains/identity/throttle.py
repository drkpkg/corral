"""
Failed sign-ins slow the guesser down, per user name and per address, separately. Only refusals
count. An unreachable KDC says nothing about the password (infrastructure/kerberos.py).

OSaaS's version keyed on an address that was a proxy's, so ten failures by anyone locked
everyone out. corral is reached directly (ADR 0010), so `remote_addr` is the client.
"""

from infrastructure.redis import get_redis
from shared.problem_details import ProblemDetailError

LIMIT = 10
WINDOW_SECONDS = 15 * 60


def _keys(username: str, address: str) -> list[str]:
    return [f"corral:signin-fail:user:{username.lower()}", f"corral:signin-fail:addr:{address}"]


def check(username: str, address: str) -> None:
    counts = get_redis().mget(_keys(username, address))
    if any(int(count or 0) >= LIMIT for count in counts):
        raise ProblemDetailError(429, "Too many failed sign-ins",
                                 f"Wait {WINDOW_SECONDS // 60} minutes.")


def failed(username: str, address: str) -> None:
    pipe = get_redis().pipeline()
    for key in _keys(username, address):
        pipe.incr(key)
        pipe.expire(key, WINDOW_SECONDS)
    pipe.execute()


def succeeded(username: str) -> None:
    get_redis().delete(_keys(username, "-")[0])
