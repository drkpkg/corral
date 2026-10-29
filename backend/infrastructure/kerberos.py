"""
The only module that talks Kerberos (ADR 0011). Two questions, both answered against the
service keytab:

* `verify_password`: the panel's form. Get a TGT with the password, then a ticket for corral's
  own `HTTP/<fqdn>` principal, and accept that ticket with the keytab. Without the second step, a
  forged KDC could vouch for anyone: a TGT proves only that something answered the AS-REQ.
* `accept_negotiate`: the CLI's `Authorization: Negotiate` (SPNEGO), accepted with the keytab.

Credentials stay in memory; nothing is written to a ticket cache on the server.

python-gssapi does not raise a failed `step()` where it happens: it keeps the error and raises it
at the next look at the context (`.complete`, `.initiator_name`). Every look at a context is
therefore inside the `except` (a forged KDC's ticket surfaced this way, test_kerberos_kdc.py).

Failures are of two kinds, from krb5's minor code (measured with a throwaway KDC, 2026-10-12):
* refused: a wrong password, an unknown principal, an expired account or password. These count
  as a failed attempt;
* unavailable: the KDC could not be reached. Nothing is known about the password, and the
  attempt does not count against the user.
"""

import base64
from dataclasses import dataclass

import gssapi
from gssapi.raw import acquire_cred_with_password

_KRB5_BASE = 0x96C73A00   # MIT krb5 error table, as an unsigned minor code
KDC_UNAVAILABLE = {_KRB5_BASE + 154, _KRB5_BASE + 156, _KRB5_BASE + 220}  # realm unknown,
#                                                     KDC unreachable, KDC address unresolvable
PASSWORD_EXPIRED = _KRB5_BASE + 23


class KerberosRefused(Exception):
    """The credentials were checked and refused."""


class KerberosUnavailable(Exception):
    """The KDC could not be asked. Whether the credentials are right is unknown."""


class KerberosNotConfigured(Exception):
    """No service principal or keytab: corral cannot verify anyone."""


@dataclass(frozen=True)
class KerberosService:
    principal: str   # HTTP/<fqdn>@REALM
    keytab: str

    def _service_name(self) -> gssapi.Name:
        return gssapi.Name(self.principal, gssapi.NameType.kerberos_principal)

    def _acceptor(self) -> gssapi.Credentials:
        if not self.principal or not self.keytab:
            raise KerberosNotConfigured("CORRAL_KERBEROS_SERVICE and CORRAL_KERBEROS_KEYTAB")
        return gssapi.Credentials(usage="accept", name=self._service_name(),
                                  store={"keytab": self.keytab})

    def verify_password(self, username: str, password: str) -> str:
        """The canonical principal (`ana@REALM`), or KerberosRefused / KerberosUnavailable."""
        acceptor = self._acceptor()
        user = gssapi.Name(username, gssapi.NameType.kerberos_principal)
        try:
            tgt = acquire_cred_with_password(user, password.encode(), usage="initiate").creds
            initiator = gssapi.SecurityContext(name=self._service_name(),
                                               creds=gssapi.Credentials(tgt), usage="initiate")
            token = initiator.step()
            acceptance = gssapi.SecurityContext(creds=acceptor, usage="accept")
            acceptance.step(token)
            if not acceptance.complete:
                raise KerberosRefused("the service ticket was not accepted")
            return str(acceptance.initiator_name)
        except gssapi.exceptions.GSSError as error:
            raise _classify(error) from None

    def accept_negotiate(self, token_b64: str) -> tuple[str, str | None]:
        """(canonical principal, the response token for mutual authentication, if any)."""
        acceptor = self._acceptor()
        try:
            token = base64.b64decode(token_b64, validate=True)
        except ValueError:
            raise KerberosRefused("the Negotiate token is not base64") from None
        acceptance = gssapi.SecurityContext(creds=acceptor, usage="accept")
        try:
            reply = acceptance.step(token)
            if not acceptance.complete:
                raise KerberosRefused("SPNEGO needs more than one round; corral does not hold "
                                      "context between requests")
            name = str(acceptance.initiator_name)
        except gssapi.exceptions.GSSError as error:
            raise _classify(error) from None
        return name, base64.b64encode(reply).decode() if reply else None


def _classify(error: gssapi.exceptions.GSSError) -> Exception:
    if error.min_code in KDC_UNAVAILABLE:
        return KerberosUnavailable("the KDC could not be reached")
    if error.min_code == PASSWORD_EXPIRED:
        return KerberosRefused("the password has expired; change it with kpasswd")
    return KerberosRefused("the credentials were refused")
