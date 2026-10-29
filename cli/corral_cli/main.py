"""
`corral`: the command line client. It talks to the same `/api/v1/` as the panel.

It signs in with your Kerberos ticket (`kinit` first), or with a machine token in CORRAL_TOKEN
(ADR 0011).
"""

import argparse
import json
import os
import sys

import httpx

from corral_cli import __version__
from corral_cli.auth import AuthError, BearerAuth, NegotiateAuth

DEFAULT_URL = "https://127.0.0.1:7443"


def _client(args, auth=True) -> httpx.Client:
    verify = args.ca_file or True
    if args.ca_file and not os.access(args.ca_file, os.R_OK):
        raise AuthError(f"cannot read the CA file {args.ca_file}")
    credentials = None
    if auth:
        credentials = BearerAuth(args.token) if args.token else NegotiateAuth(args.service)
    return httpx.Client(base_url=args.url, timeout=args.timeout, transport=args.transport,
                        verify=verify, auth=credentials)


def _get(args, path):
    """GET a protected path and print it. 0 ok, 1 refused, 3 could not ask."""
    try:
        with _client(args) as client:
            response = client.get(path)
    except AuthError as error:
        print(f"corral: {error}", file=sys.stderr)
        return 1
    except httpx.HTTPError as error:
        print(f"corral: could not reach {args.url}: {type(error).__name__}", file=sys.stderr)
        return 3
    try:
        body = response.json()
    except ValueError:
        print(f"corral: HTTP {response.status_code}, not JSON", file=sys.stderr)
        return 3
    if response.status_code >= 400:
        print(f"corral: {body.get('title')}: {body.get('detail', '')}".rstrip(": "),
              file=sys.stderr)
        return 1
    print(json.dumps(body, indent=2))
    return 0


def cmd_version(args) -> int:
    print(f"corral {__version__}")
    return 0


def cmd_health(args) -> int:
    try:
        with _client(args, auth=False) as client:
            response = client.get("/api/v1/health")
    except AuthError as error:
        print(f"corral: {error}", file=sys.stderr)
        return 1
    except httpx.HTTPError as error:
        # Could not ask: the server's health is unknown, which is not the same as down.
        print(f"health: unknown (could not reach {args.url}: {type(error).__name__})",
              file=sys.stderr)
        return 3
    try:
        body = response.json()
    except ValueError:
        print(f"health: unknown (HTTP {response.status_code}, not JSON)", file=sys.stderr)
        return 3
    if args.json:
        print(json.dumps(body, indent=2))
    else:
        print(f"health: {body.get('status')} (server {body.get('version')})")
        for name, check in sorted(body.get("checks", {}).items()):
            reason = f" ({check['reason']})" if check.get("reason") else ""
            print(f"  {name}: {check.get('status')}{reason}")
    return 0 if response.status_code == 200 and body.get("status") == "ok" else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="corral", description=__doc__.splitlines()[1])
    parser.add_argument("--url", default=os.environ.get("CORRAL_URL", DEFAULT_URL),
                        help="the corral API (default: $CORRAL_URL or %(default)s)")
    parser.add_argument("--token", default=os.environ.get("CORRAL_TOKEN"),
                        help="a machine token (default: $CORRAL_TOKEN); otherwise Kerberos")
    parser.add_argument("--service", default=os.environ.get("CORRAL_SERVICE"),
                        help="the Kerberos service name (default: HTTP@<host of --url>)")
    parser.add_argument("--ca-file", default=os.environ.get("CORRAL_CA_FILE"),
                        help="the CA of the panel's certificate (default: $CORRAL_CA_FILE)")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds per request")
    parser.set_defaults(transport=None)
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("version", help="print the client's version").set_defaults(func=cmd_version)
    health = commands.add_parser("health", help="ask the server whether it and its dependencies "
                                                "are reachable")
    health.add_argument("--json", action="store_true", help="print the raw response")
    health.set_defaults(func=cmd_health)
    commands.add_parser("whoami", help="who the server says you are").set_defaults(
        func=lambda args: _get(args, "/api/v1/auth/me"))

    cluster = commands.add_parser("cluster", help="the cluster corral manages")
    views = cluster.add_subparsers(dest="view", required=True)
    for view, help_text in (("members", "members and quorum"),
                            ("pools", "booked against real capacity"),
                            ("inventory", "every instance and volume, managed or not")):
        views.add_parser(view, help=help_text).set_defaults(
            func=lambda args, view=view: _get(args, f"/api/v1/cluster/{view}"))
    views.add_parser("show", help="the registration").set_defaults(
        func=lambda args: _get(args, "/api/v1/cluster"))

    from corral_cli.stacks import add_commands
    add_commands(commands, views)
    return parser


def main(argv=None, transport=None) -> int:
    args = build_parser().parse_args(argv)
    if transport is not None:
        args.transport = transport
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
