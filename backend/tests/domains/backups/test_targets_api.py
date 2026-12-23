import base64

import pytest

from domains.backups import targets
from domains.backups.models import RecoveryKey, Target
from domains.backups.port import Entry, MissingFile, TargetError
from infrastructure.database import db
from tests.infrastructure.targets import servers

pytestmark = pytest.mark.postgres
ADMIN = {"X-Test-As": "ana@LAB:admin"}
VIEWER = {"X-Test-As": "eva@LAB:viewer"}
URL = "/api/v1/backups/targets"


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    running = servers.Ftp(root)
    running.handler.auth_failed_timeout = 0
    running.root = root
    yield running
    running.stop()


@pytest.fixture
def api(db_app):
    return db_app.test_client()


def body(server, **changes):
    return {"name": "nas", "kind": "ftp", "prefix": "corral", "settings": server.settings(),
            **changes}


def test_a_target_is_tested_stored_and_shown_without_its_secret(api, db_app, server):
    made = api.post(URL, json=body(server), headers=ADMIN)
    assert made.status_code == 201, made.text
    target = made.get_json()
    assert target["encrypted"] is True and target["insecure"] is True
    assert target["secrets_set"] == ["password"] and "password" not in target["settings"]
    assert target["checked_at"] and target["check_error"] is None
    assert [p for p in server.root.rglob("*") if p.is_file()] == []     # the test file is gone
    listed = api.get(URL, headers=VIEWER)
    assert listed.get_json()["targets"] == [target]
    assert servers.PASSWORD not in made.text + listed.text
    with db_app.app_context():
        stored = db.session.execute(db.select(Target)).scalar_one()
        assert servers.PASSWORD not in stored.settings_encrypted


def test_a_target_that_fails_its_test_is_not_stored(api, server):
    refused = api.post(URL, headers=ADMIN, json=body(
        server, settings={**server.settings(), "password": "wrong"}))
    assert refused.status_code == 422 and "530" in refused.get_json()["detail"]
    overview = api.get(URL, headers=VIEWER).get_json()
    assert overview["targets"] == [] and overview["recovery_key"]["exists"] is False


@pytest.mark.parametrize("change", [
    {"name": "Bad Name"}, {"kind": "tape"}, {"kind": ["ftp"]}, {"prefix": "../up"},
    {"prefix": ""}, {"encrypted": "no"}, {"settings": None},
    {"settings": {"host": "h", "user": "u"}},
    {"settings": {"host": "h", "user": "u\r\nDELE x", "password": "p"}},
    {"settings": {"host": "h", "user": "u", "password": "p", "port": "21"}},
    {"settings": {"host": "h", "user": "u", "password": "p", "other": 1}},
])
def test_an_invalid_target_is_refused_before_it_is_tried(api, server, monkeypatch, change):
    monkeypatch.setattr(targets, "check", lambda target: pytest.fail("it was tried"))
    assert api.post(URL, json=body(server, **change), headers=ADMIN).status_code == 422


def test_a_name_is_used_once(api, server):
    assert api.post(URL, json=body(server), headers=ADMIN).status_code == 201
    assert api.post(URL, json=body(server), headers=ADMIN).status_code == 409


def test_an_edit_keeps_a_secret_left_out(api, server):
    api.post(URL, json=body(server, encrypted=False), headers=ADMIN)
    settings = server.settings()
    del settings["password"]
    edited = api.put(f"{URL}/nas", json={"settings": settings}, headers=ADMIN)
    assert edited.status_code == 200, edited.text
    assert edited.get_json()["encrypted"] is False
    wrong = api.put(f"{URL}/nas", headers=ADMIN,
                    json={"settings": {**settings, "password": "wrong"}})
    assert wrong.status_code == 422
    assert api.post(f"{URL}/nas/check", headers=ADMIN).get_json()["check_error"] is None


def test_a_check_that_fails_is_recorded(api, server):
    api.post(URL, json=body(server), headers=ADMIN)
    server.stop()
    checked = api.post(f"{URL}/nas/check", headers=ADMIN)
    assert checked.status_code == 200 and checked.get_json()["check_error"]


def test_deleting_forgets_the_target_and_keeps_the_files_and_the_key(api, server):
    api.post(URL, json=body(server), headers=ADMIN)
    (server.root / "corral" / "kept").write_text("x")
    assert api.delete(f"{URL}/nas", headers=ADMIN).status_code == 204
    overview = api.get(URL, headers=VIEWER).get_json()
    assert overview["targets"] == [] and overview["recovery_key"]["exists"] is True
    assert (server.root / "corral" / "kept").exists()
    assert api.delete(f"{URL}/nas", headers=ADMIN).status_code == 404


def test_there_is_one_recovery_key_and_its_download_is_recorded(api, db_app, server):
    assert api.post("/api/v1/backups/recovery-key", headers=ADMIN).status_code == 404
    api.post(URL, json=body(server), headers=ADMIN)
    first = api.post("/api/v1/backups/recovery-key", headers=ADMIN)
    api.post(URL, json=body(server, name="second"), headers=ADMIN)
    again = api.post("/api/v1/backups/recovery-key", headers=ADMIN)
    key = first.get_json()["recovery_key"]
    assert again.get_json()["recovery_key"] == key
    assert len(base64.urlsafe_b64decode(key + "=")) == 32
    assert first.headers["Cache-Control"] == "no-store"
    shown = api.get(URL, headers=VIEWER)
    assert shown.get_json()["recovery_key"]["downloaded_by"] == "ana@LAB"
    assert key not in shown.text
    with db_app.app_context():
        assert key not in db.session.execute(db.select(RecoveryKey)).scalar_one().key_encrypted


@pytest.mark.parametrize("method, path", [
    ("post", URL), ("put", f"{URL}/nas"), ("post", f"{URL}/nas/check"), ("delete", f"{URL}/nas"),
    ("post", "/api/v1/backups/recovery-key")])
def test_a_viewer_changes_nothing(api, method, path):
    assert getattr(api, method)(path, json={}, headers=VIEWER).status_code == 403


class Memory:
    def __init__(self):
        self.files = {}

    def put(self, path, data):
        self.files[path] = data

    def get(self, path, start=0, length=None):
        return self.files[path][start:None if length is None else start + length]

    def size(self, path):
        if path not in self.files:
            raise MissingFile(path)
        return len(self.files[path])

    def list(self, directory):
        return iter([Entry(p, len(d)) for p, d in self.files.items()
                     if p.startswith(directory + "/")])

    def delete(self, path):
        self.files.pop(path, None)

    def close(self):
        pass


def test_check_passes_a_target_that_works():
    targets.check(Memory())


@pytest.mark.parametrize("broken", [
    {"get": lambda self, path, start=0, length=None: self.files[path]},     # ignores the range
    {"get": lambda self, path, start=0, length=None: b"other"},
    {"size": lambda self, path: 1},
    {"list": lambda self, directory: iter([])},
    {"delete": lambda self, path: None},
])
def test_check_finds_what_a_target_gets_wrong(broken):
    with pytest.raises(TargetError):
        targets.check(type("Broken", (Memory,), broken)())
