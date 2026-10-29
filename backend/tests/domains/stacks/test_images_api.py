"""
The image cache through the panel's API, against a simulated Incus: every project, which
instances came from each image, deleting one (admin only), and unknown when Incus cannot be read.
"""

import pytest

from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER

pytestmark = pytest.mark.postgres
BASE = "/api/v1/cluster/images"
DEBIAN, UBUNTU = "9d70a585" + "0" * 56, "50cc57f2" + "1" * 56


def image(fingerprint, description, used, project="default"):
    """In the shape gb answered (2026-10-13)."""
    return {"fingerprint": fingerprint, "project": project, "size": 139387560,
            "type": "container", "cached": True, "auto_update": True, "aliases": [],
            "update_source": {"server": "https://images.linuxcontainers.org",
                              "alias": "debian/13", "protocol": "simplestreams"},
            "properties": {"description": description}, "created_at": "2026-10-12T00:00:00Z",
            "last_used_at": used}


@pytest.fixture
def cached(sim):
    sim.add_unmanaged("dns")
    sim.instance("dns")["config"] = {"volatile.base_image": DEBIAN}
    sim.images = [image(UBUNTU, "Ubuntu resolute", "2026-10-12T19:48:19Z"),
                  image(DEBIAN, "Debian 13", "2026-10-12T22:23:47Z")]
    return sim.images


def test_images_newest_use_first_with_the_instances_made_from_them(api, cached):
    body = api.get(BASE, headers=VIEWER).get_json()
    assert body["status"] == "ok"
    assert [(i["description"], i["made_from"]) for i in body["images"]] == [
        ("Debian 13", ["dns"]), ("Ubuntu resolute", [])]
    assert body["images"][0]["source"] == "https://images.linuxcontainers.org debian/13"


def test_only_an_admin_deletes_an_image(api, cached):
    assert api.delete(f"{BASE}/default/{UBUNTU}", headers=OPERATOR).status_code == 403
    response = api.delete(f"{BASE}/default/{UBUNTU}", headers=ADMIN)
    assert response.get_json()["outcome"] == "succeeded"
    assert [i["fingerprint"] for i in cached] == [DEBIAN]
    assert api.delete(f"{BASE}/default/{UBUNTU}", headers=ADMIN).status_code == 404
    assert api.delete(f"{BASE}/default/not-hex", headers=ADMIN).status_code == 404
    assert api.delete(f"{BASE}/nope/{DEBIAN}", headers=ADMIN).status_code == 404


def test_unknown_when_incus_cannot_be_read(api, sim):
    sim.images_error = "database is locked"
    body = api.get(BASE, headers=VIEWER).get_json()
    assert body == {"status": "unknown", "images": [],
                    "reason": body["reason"]} and "database is locked" in body["reason"]


def test_only_an_admin_pulls_an_image_named_as_a_manifest_names_it(api, sim):
    body = {"project": "default", "image": {"incus": "images:debian/13"}, "type": "vm"}
    assert api.post(BASE, json=body, headers=OPERATOR).status_code == 403
    response = api.post(BASE, json=body, headers=ADMIN)
    assert response.get_json()["outcome"] == "succeeded"
    source = sim.images[-1]["update_source"]
    assert (source["server"], source["alias"], source["mode"], source["image_type"]) == (
        "https://images.linuxcontainers.org", "debian/13", "pull", "virtual-machine")
    pulled = api.get(BASE, headers=VIEWER).get_json()["images"]
    assert [(i["type"], i["cached"]) for i in pulled] == [("virtual-machine", False)]


def test_a_pull_refuses_what_a_manifest_would_refuse(api, sim):
    for image in ({"incus": "debian/13"}, {"oci": "nginx"}, "images:debian/13"):
        response = api.post(BASE, json={"project": "default", "image": image}, headers=ADMIN)
        assert response.status_code == 422, image
    response = api.post(BASE, json={"project": "nope", "image": {"incus": "images:debian/13"}},
                        headers=ADMIN)
    assert response.status_code == 404
    assert sim.images == []
