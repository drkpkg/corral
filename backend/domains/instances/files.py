"""
Files inside any instance, from the panel (ADR 0015): browse and download for an admin, on any
instance (a stack's files can hold its secrets, and an admin can open its terminal anyway);
upload and delete only on an unmanaged one, whose files no manifest declares. Downloads, uploads
and deletes are recorded; browsing is not.
"""

from contextlib import ExitStack

from domains.instances.service import _act, _incus, _record, _target, refuse_copy
from infrastructure.incus import IncusError
from shared.problem_details import ProblemDetailError

UPLOAD_LIMIT = 64 * 2**20
MODE = ("0600", "0640", "0644", "0700", "0750", "0755")


def _path(path: str | None) -> str:
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path or len(path) > 4096:
        raise ProblemDetailError(422, "Path", "An absolute path inside the instance.")
    return path


def stat(project: str, name: str, path: str) -> dict:
    path = _path(path)
    with _incus() as incus:
        target = _target(incus, project, name)
        refuse_copy(target)
        try:
            info = incus.stat_path(target.scope, name, path)
        except IncusError as error:
            raise ProblemDetailError(422, "Incus refused", error.message) from None
    if info is None:
        raise ProblemDetailError(404, "No such path", f"{name} has no {path}.")
    return {"path": path, **info}


def download(project: str, name: str, path: str, principal: str):
    """The file's bytes as they arrive, its length, and its base name."""
    path = _path(path)
    stack = ExitStack()
    try:
        incus = stack.enter_context(_incus())
        target = _target(incus, project, name)
        refuse_copy(target)
        try:
            response = incus.open_path(target.scope, name, path)
        except IncusError as error:
            raise ProblemDetailError(422, "Incus refused", error.message) from None
        if response is None:
            raise ProblemDetailError(404, "No such path", f"{name} has no {path}.")
        stack.callback(response.close)
        if response.headers.get("x-incus-type", "file") != "file":
            raise ProblemDetailError(422, "Not a file", f"{path} is a "
                                     f"{response.headers.get('x-incus-type')}.")
    except BaseException:
        stack.close()
        raise
    _record(principal, project, name, target, "file-download", "succeeded", "", path)

    def chunks():
        with stack:
            yield from response.iter_bytes(1 << 20)
    return chunks(), response.headers.get("content-length"), path.rsplit("/", 1)[-1] or "file"


def upload(project: str, name: str, path: str, content: bytes, mode: str,
           principal: str) -> dict:
    path = _path(path)
    if mode not in MODE:
        raise ProblemDetailError(422, "Mode", f"One of {', '.join(MODE)}.")
    if len(content) > UPLOAD_LIMIT:
        raise ProblemDetailError(413, "Too large", "At most 64 MiB; use the terminal for more.")

    def run(incus, target):
        incus.push_file(target.scope, target.owner, name, path, content, mode=mode)
        return "succeeded", f"{len(content)} bytes"
    return _act(principal, project, name, "file-upload", run, detail=path, only_unmanaged=True)


def delete(project: str, name: str, path: str, principal: str) -> dict:
    path = _path(path)
    if path == "/":
        raise ProblemDetailError(422, "Path", "Not the root.")

    def run(incus, target):
        incus.delete_file(target.scope, target.owner, name, path)
        return "succeeded", f"{path} deleted"
    return _act(principal, project, name, "file-delete", run, detail=path, only_unmanaged=True)
