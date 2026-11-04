"""An Incus that answers with responses recorded from the lab (lab/record-incus-fixtures.py)."""

import json
import pathlib

import httpx

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
STACK = "11111111-1111-4111-8111-111111111111"   # the stack the recorded objects belong to


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _member(name: str) -> dict:
    """One member as GET /1.0/cluster/members/<name> answers, from the recorded list."""
    record = fixture("cluster_members")
    member = next(m for m in record["body"]["metadata"] if m["server_name"] == name)
    return {**record, "body": {**record["body"], "metadata": member}}


class FakeIncus:
    """Routes (method, path) to a recorded fixture, and keeps every request it was sent."""

    def __init__(self, routes: dict | None = None):
        self.routes = {
            ("GET", "/1.0"): "server",
            ("GET", "/1.0/cluster/members"): "cluster_members",
            ("GET", "/1.0/cluster/members/corral-lab-2"): _member("corral-lab-2"),
            ("GET", "/1.0/cluster/members/nope"): "member_unknown",
            ("GET", "/1.0/projects/default"): "project_default",
            ("GET", "/1.0/projects/nope"): "project_unknown",
            **(routes or {}),
        }
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        name = self.routes.get((request.method, request.url.path))
        if name is None:
            return httpx.Response(404, json={"type": "error", "error_code": 404,
                                             "error": "not routed in FakeIncus"})
        if isinstance(name, list):            # successive answers; the last one repeats
            name = name.pop(0) if len(name) > 1 else name[0]
        if isinstance(name, Exception):
            raise name
        record = name if isinstance(name, dict) else fixture(name)
        headers = {"ETag": record["etag"]} if record.get("etag") else {}
        return httpx.Response(record["http_status"], json=record["body"], headers=headers)

    def sent(self, method: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method]
