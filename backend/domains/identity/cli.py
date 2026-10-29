"""
`flask roles ...`: the role map from the server's shell, for the first admin (setup, PLAN 1.7)
and for recovery when no admin can sign in. Running it needs access to corral's configuration
and database, which is root's or the corral user's on the host.
"""

import click
from flask.cli import AppGroup

from domains.identity import roles
from shared.problem_details import ProblemDetailError

roles_cli = AppGroup("roles", help="Grant, revoke and list roles (ADR 0011).")


@roles_cli.command("grant")
@click.argument("principal")
@click.argument("role")
def grant(principal, role):
    try:
        row = roles.grant(principal, role, granted_by="local:flask-roles")
    except ProblemDetailError as error:
        raise click.ClickException(f"{error.title}: {error.detail or ''}") from None
    click.echo(f"{row.principal}: {row.role}")


@roles_cli.command("revoke")
@click.argument("principal")
def revoke(principal):
    try:
        roles.revoke(principal)
    except ProblemDetailError as error:
        raise click.ClickException(f"{error.title}: {error.detail or ''}") from None
    click.echo(f"{principal}: revoked")


@roles_cli.command("list")
def listing():
    for row in roles.listing():
        click.echo(f"{row['principal']}\t{row['role']}")
