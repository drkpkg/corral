"""
A simplestreams image server's catalog (images.linuxcontainers.org): its index, then each
`image-downloads` product list the index names. Read from corral's host over HTTPS. Incus has no
endpoint that lists a remote server; `incus image list images:` reads the server from the client
the same way. Nothing here reaches Incus.
"""

import httpx

TIMEOUT = 20.0
INDEX = "streams/v1/index.json"


class CatalogUnreadable(Exception):
    pass


def products(server: str, transport: httpx.BaseTransport | None = None) -> dict:
    """Every product the server lists, keyed as it keys them (`debian:trixie:amd64:default`)."""
    try:
        with httpx.Client(base_url=server, timeout=TIMEOUT, transport=transport,
                          follow_redirects=True) as client:
            index = _json(client, INDEX).get("index") or {}
            paths = [entry.get("path") for entry in index.values()
                     if entry.get("datatype") == "image-downloads" and entry.get("path")]
            if not paths:
                raise CatalogUnreadable(f"{server} lists no image downloads")
            found = {}
            for path in paths:
                found.update(_json(client, path).get("products") or {})
            return found
    except httpx.HTTPError as error:
        raise CatalogUnreadable(f"{server}: {error}") from None


def _json(client: httpx.Client, path: str) -> dict:
    response = client.get(path)
    response.raise_for_status()
    try:
        body = response.json()
    except ValueError:
        raise CatalogUnreadable(f"{path} is not JSON") from None
    if not isinstance(body, dict):
        raise CatalogUnreadable(f"{path} is not a simplestreams document")
    return body
