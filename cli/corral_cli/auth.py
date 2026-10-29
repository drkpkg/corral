"""
How the CLI proves who it is (ADR 0011).

* `CORRAL_TOKEN` (or `--token`): a machine's bearer token.
* Otherwise SPNEGO with the user's Kerberos ticket (`kinit` first). The server's reply is checked
  (mutual authentication). A server that cannot prove it holds corral's key is refused, so a
  machine in the middle cannot pose as corral.
"""

import base64

import httpx

SPNEGO = "1.3.6.1.5.5.2"


class AuthError(Exception):
    pass


class BearerAuth(httpx.Auth):
    def __init__(self, token: str):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


class NegotiateAuth(httpx.Auth):
    def __init__(self, service: str | None = None):
        self.service = service   # defaults to HTTP@<host of the URL>

    def auth_flow(self, request):
        try:
            import gssapi
        except ImportError:
            raise AuthError("signing in with Kerberos needs gssapi "
                            "(pip install 'corral-cli[kerberos]'), or set CORRAL_TOKEN") from None
        name = gssapi.Name(self.service or f"HTTP@{request.url.host}",
                           gssapi.NameType.hostbased_service)
        try:
            context = gssapi.SecurityContext(name=name, usage="initiate",
                                             mech=gssapi.OID.from_int_seq(SPNEGO),
                                             flags=gssapi.RequirementFlag.mutual_authentication)
            token = context.step()
        except gssapi.exceptions.GSSError as error:
            raise AuthError(f"no usable Kerberos ticket for {name} (run kinit): "
                            f"{error.gen_message().splitlines()[-1]}") from None
        request.headers["Authorization"] = "Negotiate " + base64.b64encode(token).decode()
        response = yield request
        header = response.headers.get("WWW-Authenticate", "")
        if response.status_code < 400:
            if not header.startswith("Negotiate "):
                raise AuthError("the server did not prove its identity (no mutual "
                                "authentication)")
            try:
                context.step(base64.b64decode(header[len("Negotiate "):]))
            except gssapi.exceptions.GSSError:
                raise AuthError("the server failed mutual authentication") from None
            if not context.complete:
                raise AuthError("the server's mutual authentication did not complete")
