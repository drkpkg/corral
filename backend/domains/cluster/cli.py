"""
`corral-manage cluster ...`: what setup needs from the server's shell (PLAN 1.7).

* `show`: the registration as JSON, exit 3 when there is none.
* `register`: reads the registration as JSON on stdin. The client key travels on stdin, never in
  argv.
* `backing POOL MEMBER DIR_POOL`: records which dir pool shares a loop pool's filesystem.
* `settings`: reads `{"stack_pool": ..., "stack_network": ...}` on stdin and stores them, after
  checking them against Incus.
"""

import json
import sys

import click
from flask.cli import AppGroup

from domains.cluster import registration
from domains.cluster.models import Cluster, PoolBacking
from infrastructure.database import db
from shared.problem_details import ProblemDetailError

cluster_cli = AppGroup("cluster", help="The registered cluster (ADR 0001).")


def _fail(error: ProblemDetailError):
    raise click.ClickException(f"{error.title}: {error.detail or ''}")


@cluster_cli.command("show")
def show():
    cluster = db.session.execute(db.select(Cluster)).scalar_one_or_none()
    if cluster is None:
        click.echo("no cluster registered", err=True)
        sys.exit(3)
    described = registration.describe(cluster)
    described["backings"] = {
        row.pool: {"member": row.member, "dir_pool": row.dir_pool}
        for row in db.session.execute(db.select(PoolBacking)).scalars()}
    click.echo(json.dumps(described, indent=2))


@cluster_cli.command("register")
def register():
    body = json.loads(sys.stdin.read())
    try:
        cluster = registration.register(
            name=body["name"], addresses=body["addresses"],
            server_cert=body["server_certificate"], client_cert=body["client_certificate"],
            client_key=body["client_key"], domain=body.get("domain"),
            principal="local:corral-setup", stack_pool=body.get("stack_pool"),
            stack_network=body.get("stack_network"))
    except ProblemDetailError as error:
        _fail(error)
    click.echo(f"registered {cluster.name}")


@cluster_cli.command("backing")
@click.argument("pool")
@click.argument("member")
@click.argument("dir_pool")
def backing(pool, member, dir_pool):
    from domains.cluster import pools
    try:
        pools.record_backing(pool, member, dir_pool, "local:corral-setup")
    except ProblemDetailError as error:
        _fail(error)
    click.echo(f"{pool} on {member}: backed by {dir_pool}")


@cluster_cli.command("settings")
def settings():
    from domains.cluster.connection import registered_cluster
    body = json.loads(sys.stdin.read())
    try:
        cluster = registration.update_settings(registered_cluster(lock=True), body)
    except ProblemDetailError as error:
        _fail(error)
    click.echo(f"stack pool {cluster.stack_pool}, stack network {cluster.stack_network}")
