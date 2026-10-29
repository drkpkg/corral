"""Opens the Incus client for the registered cluster. Nothing else builds one from the database."""

from contextlib import contextmanager

from flask import current_app

from domains.cluster.models import Cluster
from infrastructure.database import db
from infrastructure.incus import IncusClient
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError

TRANSPORT = "corral_incus_transport"   # tests set an httpx transport here; production never does


def registered_cluster(lock: bool = False) -> Cluster:
    query = db.select(Cluster)
    if lock:
        query = query.with_for_update()   # cluster-level work is serialised (ADR 0005, rule 7)
    cluster = db.session.execute(query).scalar_one_or_none()
    if cluster is None:
        raise ProblemDetailError(404, "No cluster registered",
                                 "Register the cluster first (POST /api/v1/cluster).")
    return cluster


def build_client(addresses, server_cert, client_cert, client_key) -> IncusClient:
    return IncusClient(list(addresses), client_cert=client_cert, client_key=client_key,
                       server_cert=server_cert, transport=current_app.extensions.get(TRANSPORT))


@contextmanager
def incus_for(cluster: Cluster):
    client = build_client(cluster.addresses, cluster.server_cert, cluster.client_cert,
                          decrypt(cluster.client_key_encrypted))
    try:
        yield client
    finally:
        client.close()
