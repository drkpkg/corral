"""
The remote catalog through the panel's API, against a simulated images.linuxcontainers.org and a
simulated Incus: each product's latest build and what it offers, the members' architectures,
which cached images came from each product, the hour it is kept, and unknown when either side
cannot be read.
"""

import httpx
import pytest

from domains.cluster import images
from tests.domains.stacks.conftest import VIEWER
from tests.domains.stacks.test_images_api import DEBIAN

pytestmark = pytest.mark.postgres
BASE = "/api/v1/cluster/images/remote"
SERVER = "https://images.linuxcontainers.org"


def build(serial, *ftypes):
    return {serial: {"items": {f: {"ftype": f, "size": size, "path": f"x/{f}"}
                               for f, size in ftypes}}}


def products():
    """In the shape the server answered (2026-11-04), cut down."""
    full = [("incus.tar.xz", 1200), ("squashfs", 105529344), ("disk-kvm.img", 365048320)]
    return {
        "debian:trixie:amd64:default": {
            "aliases": "debian/trixie/default,debian/13/default,debian/trixie,debian/13",
            "arch": "amd64", "os": "Debian", "release": "trixie", "release_title": "trixie",
            "variant": "default", "requirements": {},
            "versions": {**build("20261102_05:24", *full), **build("20261103_05:24", *full)}},
        "debian:trixie:arm64:default": {
            "aliases": "debian/trixie/default,debian/13/default,debian/trixie,debian/13",
            "arch": "arm64", "os": "Debian", "release": "trixie", "variant": "default",
            "versions": build("20261103_05:24", *full)},
        "ubuntu:noble:amd64:desktop": {
            "aliases": "ubuntu/noble/desktop,ubuntu/24.04/desktop", "arch": "amd64",
            "os": "Ubuntu", "release": "noble", "variant": "desktop",
            "requirements": {"secureboot": "false"},
            "versions": build("20261103_07:42", ("incus.tar.xz", 1200),
                              ("disk-kvm.img", 1200827392))},
        "centos:10-Stream:amd64:default": {
            "aliases": "centos/10-Stream/default,centos/10-Stream", "arch": "amd64",
            "os": "Centos", "release": "10-Stream", "variant": "default",
            "versions": build("20261103_07:08", *full)},
        "broken:1:amd64:default": {
            "aliases": "broken/1", "arch": "amd64", "os": "Broken", "variant": "default",
            "versions": build("20261103_00:00", ("squashfs", 1))},
        "empty:1:amd64:default": {"aliases": "empty/1", "arch": "amd64", "versions": {}},
    }


class Server:
    def __init__(self):
        self.reads = 0
        self.fail: int | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "images.linuxcontainers.org"
        if self.fail:
            return httpx.Response(self.fail)
        if request.url.path == "/streams/v1/index.json":
            self.reads += 1
            return httpx.Response(200, json={"index": {
                "images": {"datatype": "image-downloads", "path": "streams/v1/images.json"}}})
        if request.url.path == "/streams/v1/images.json":
            return httpx.Response(200, json={"products": products()})
        return httpx.Response(404)


@pytest.fixture
def server(stacks_app):
    server = Server()
    stacks_app.extensions[images.TRANSPORT] = httpx.MockTransport(server)
    images.forget_catalog()
    yield server
    images.forget_catalog()


def test_each_product_shows_its_latest_build_and_what_it_offers(api, server):
    body = api.get(BASE, headers=VIEWER).get_json()
    assert body["status"] == "ok" and body["server"] == SERVER
    assert body["architectures"] == ["amd64"]
    shown = {(i["alias"], i["architecture"]): i for i in body["images"]}
    assert sorted(shown) == [("centos/10-Stream", "amd64"), ("debian/13", "amd64"),
                             ("debian/13", "arm64"), ("ubuntu/24.04/desktop", "amd64")]
    debian = shown[("debian/13", "amd64")]
    assert (debian["serial"], debian["built_at"]) == ("20261103_05:24",
                                                      "2026-11-03T05:24:00+00:00")
    assert (debian["container_size"], debian["vm_size"]) == (105529344, 365048320)
    desktop = shown[("ubuntu/24.04/desktop", "amd64")]
    assert (desktop["container_size"], desktop["vm_size"]) == (None, 1200827392)
    assert desktop["requirements"] == {"secureboot": "false"}
    assert [i["alias"] for i in body["images"]][:3] == ["centos/10-Stream", "debian/13",
                                                        "debian/13"]


def test_a_cached_image_is_marked_on_the_product_it_came_from(api, server, sim):
    sim.images = [{"fingerprint": DEBIAN, "project": "default", "type": "container",
                   "architecture": "x86_64", "update_source": {
                       "server": SERVER, "alias": "debian/13", "protocol": "simplestreams"}}]
    shown = {(i["alias"], i["architecture"]): i["local"]
             for i in api.get(BASE, headers=VIEWER).get_json()["images"]}
    assert shown[("debian/13", "amd64")] == [
        {"project": "default", "fingerprint": DEBIAN, "type": "container"}]
    assert shown[("debian/13", "arm64")] == []
    assert shown[("centos/10-Stream", "amd64")] == []


def test_the_catalog_is_kept_and_a_refresh_soon_after_is_answered_from_it(api, server,
                                                                          monkeypatch):
    for _ in range(2):
        api.get(f"{BASE}?refresh=1", headers=VIEWER)
    assert server.reads == 1
    monkeypatch.setattr(images, "REFRESH_SECONDS", 0)
    api.get(BASE, headers=VIEWER)
    assert server.reads == 1
    api.get(f"{BASE}?refresh=1", headers=VIEWER)
    assert server.reads == 2


def test_unknown_when_the_server_cannot_be_read(api, server):
    server.fail = 503
    body = api.get(BASE, headers=VIEWER).get_json()
    assert body["status"] == "unknown" and body["images"] == []
    assert "503" in body["reason"]


def test_architectures_and_cached_copies_are_unknown_when_incus_cannot_be_read(api, server, sim):
    sim.images_error = "database is locked"
    body = api.get(BASE, headers=VIEWER).get_json()
    assert body["status"] == "ok" and body["architectures"] is None
    assert {i["local"] is None for i in body["images"]} == {True}


def test_every_offered_alias_is_one_a_pull_accepts(api, server):
    for image in api.get(BASE, headers=VIEWER).get_json()["images"]:
        assert images._image_problems({"incus": f"images:{image['alias']}"}) == []
