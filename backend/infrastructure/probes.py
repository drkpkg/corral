"""
`tcp` and `http` probes, from corral's host to an instance's address on the member bridge
(docs/manifest.md, "Probes"). They mean something only when corral runs on the instance's member;
domains/stacks/vantage.py decides that. `exec` probes go through the Incus API
(domains/stacks/actions.py).

A probe has three results. `fail` means the probe ran and the service said no (refused, a wrong
status). `unknown` means the probe could not run (no route to the bridge, no address), and it is
never reported as `fail`.
"""

import errno
import socket
import ssl

import httpx

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
_UNREACHABLE = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL}


def on_this_host(address: str) -> bool:
    """Is `address` one of this host's own? Only a local address can be bound."""
    try:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.bind((address, 0))
    except OSError:
        return False
    return True


def tcp(address: str, port: int, timeout: float = 3.0) -> tuple[str, str]:
    try:
        with socket.create_connection((address, port), timeout=timeout):
            return PASS, f"tcp {address}:{port} accepted"
    except ConnectionRefusedError:
        return FAIL, f"tcp {address}:{port} refused"
    except TimeoutError:
        return FAIL, f"tcp {address}:{port} did not answer in {timeout:g}s"
    except OSError as error:
        if error.errno in _UNREACHABLE:
            return UNKNOWN, f"tcp {address}:{port}: {error.strerror} (is corral on the bridge?)"
        return UNKNOWN, f"tcp {address}:{port}: {error.strerror or type(error).__name__}"


def http(address: str, port: int, path: str, expect: int, timeout: float = 5.0) -> tuple[str, str]:
    host = f"[{address}]" if ":" in address else address
    url = f"http://{host}:{port}{path}"
    try:
        response = httpx.get(url, timeout=timeout, follow_redirects=False)
    except httpx.ConnectError as error:
        cause = error.__cause__ or error.__context__
        if isinstance(cause, ConnectionRefusedError) or "refused" in str(error).lower():
            return FAIL, f"GET {url}: refused"
        return UNKNOWN, f"GET {url}: {error}"
    except httpx.TimeoutException:
        return FAIL, f"GET {url}: no answer in {timeout:g}s"
    except httpx.HTTPError as error:
        return FAIL, f"GET {url}: {type(error).__name__}"
    if response.status_code == expect:
        return PASS, f"GET {url}: {response.status_code}"
    return FAIL, f"GET {url}: {response.status_code}, expected {expect}"


def _status_line(sock) -> tuple[int | None, dict]:
    data = b""
    while b"\r\n\r\n" not in data and len(data) < 65536:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    head = data.split(b"\r\n\r\n", 1)[0].decode(errors="replace").split("\r\n")
    parts = head[0].split(" ", 2) if head else []
    status = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None
    headers = {}
    for line in head[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    return status, headers


def _ask(address: str, port: int, host: str, tls: bool, timeout: float):
    request = (f"GET / HTTP/1.1\r\nHost: {host}\r\nUser-Agent: corral-route-check\r\n"
               f"Connection: close\r\n\r\n").encode()
    with socket.create_connection((address, port), timeout=timeout) as raw:
        if tls:
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE     # `tls internal`: the CA is the ingress's own
            with context.wrap_socket(raw, server_hostname=host) as sock:
                sock.sendall(request)
                return _status_line(sock)
        raw.sendall(request)
        return _status_line(raw)


def route(address: str, https_port: int, http_port: int, host: str,
          timeout: float = 5.0) -> tuple[str, str]:
    """A published route, asked the way a client on the LAN would: HTTPS to the member's address
    with the route's name (SNI and Host), and plain HTTP, which must redirect to the HTTPS URL
    with its port. A 502, 503 or 504 is the ingress saying the service did not answer."""
    https_url = f"https://{host}" + ("" if https_port == 443 else f":{https_port}")
    try:
        status, _ = _ask(address, https_port, host, True, timeout)
        redirect, headers = _ask(address, http_port, host, False, timeout)
    except ConnectionRefusedError:
        return FAIL, f"{address}: the ingress port refused the connection"
    except TimeoutError:
        return FAIL, f"{address}: no answer from the ingress in {timeout:g}s"
    except OSError as error:
        if error.errno in _UNREACHABLE:
            return UNKNOWN, f"{address}: {error.strerror} (is corral's host on the LAN?)"
        return FAIL, f"{address}: {error.strerror or type(error).__name__}"
    if status is None:
        return FAIL, f"{https_url}: no HTTP answer"
    if status in (502, 503, 504):
        return FAIL, f"{https_url}: {status} from the ingress: the service did not answer it"
    location = headers.get("location", "")
    if redirect not in (301, 302, 307, 308) or not location.startswith(https_url):
        return FAIL, (f"http://{host}:{http_port}/ answered {redirect} to {location or 'nowhere'},"
                      f" not to {https_url}")
    return PASS, f"{https_url}: {status}; http redirects to it"
