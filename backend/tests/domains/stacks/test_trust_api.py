"""
The trust store through the panel's API, read-only and for admins: corral's own certificate
first and marked, the limits of each, and the expiry read from the certificate itself.
"""

import pytest

from domains.cluster.registration import fingerprint
from tests.domains.stacks.conftest import ADMIN, LAB_CERT, OPERATOR

pytestmark = pytest.mark.postgres


def test_an_admin_reads_the_trust_store(api, sim):
    sim.certificates = [
        {"name": "incus-ui.crt", "type": "client", "fingerprint": "23de" * 16,
         "certificate": "not a pem", "restricted": True, "projects": ["lab"]},
        {"name": "corral", "type": "client", "fingerprint": fingerprint(LAB_CERT),
         "certificate": LAB_CERT, "restricted": False, "projects": []},
        {"name": "node01", "type": "server", "fingerprint": "0360" * 16, "certificate": LAB_CERT},
    ]
    assert api.get("/api/v1/cluster/certificates", headers=OPERATOR).status_code == 403
    body = api.get("/api/v1/cluster/certificates", headers=ADMIN).get_json()
    assert [(c["name"], c["corral"]) for c in body["certificates"]] == [
        ("corral", True), ("incus-ui.crt", False), ("node01", False)]
    assert body["certificates"][0]["expires_at"].startswith("20")
    assert (body["certificates"][1]["restricted"], body["certificates"][1]["projects"],
            body["certificates"][1]["expires_at"]) == (True, ["lab"], None)
