#!/usr/bin/env python3
"""
Rewrites backup/index.yaml in a volume archive as it passes from stdin to stdout, so that an
import creates the volume under a new name and with new keys (ADR 0020, "Restore").

    volume-import-rewrite.py --name bk1-data-new --drop-prefix user.corral. \
        --set user.corral.stack=<uuid> --set user.corral.volume=data --size 2GiB < in.tar > out.tar

    volume-import-rewrite.py --index edited-index.yaml < in.tar > out.tar

The index is the archive's first entry. Only its header and its content change: the size field,
the checksum and the padding to 512 bytes. Everything after it is copied as it is, so the
archive's length changes by a multiple of 512.

Incus takes the volume's name from the top-level `name` (or from X-Incus-name) and its whole
config from `config.volume.config`, `volatile.*` keys included. It ignores `config.volume.name`,
`pool`, `backend` and `project` (lab/README.md, "Volume import for a restore").
"""

import argparse
import sys

import yaml

BLOCK = 512
INDEX = "backup/index.yaml"


class Loader(yaml.SafeLoader):
    """created_at stays text: PyYAML would cut its nanoseconds and write it back with a space."""


Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()}


class Dumper(yaml.SafeDumper):
    """Go's yaml reads a plain timestamp into time.Time, so it is written unquoted."""


Dumper.yaml_implicit_resolvers = Loader.yaml_implicit_resolvers


def read_exactly(stream, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise SystemExit(f"the archive ended after {len(data)} of {size} bytes")
        data += chunk
    return data


def header_for(header: bytes, size: int) -> bytes:
    """The same header with another size, and the checksum that goes with it."""
    fields = bytearray(header)
    fields[124:136] = f"{size:011o}\0".encode()
    fields[148:156] = b" " * 8
    fields[148:156] = f"{sum(fields):06o}\0 ".encode()
    return bytes(fields)


def edited(index: dict, args) -> dict:
    if index.get("snapshots") or index["config"].get("volume_snapshots"):
        raise SystemExit("the archive holds snapshots, which carry keys of their own")
    volume = index["config"]["volume"]
    if args.name:
        index["name"] = volume["name"] = args.name
    config = volume["config"]
    for prefix in args.drop_prefix:
        for key in [k for k in config if k.startswith(prefix)]:
            del config[key]
    for pair in args.set:
        key, _, value = pair.partition("=")
        config[key] = value
    if args.size:
        config["size"] = args.size
    return index


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--drop-prefix", action="append", default=[])
    parser.add_argument("--size")
    parser.add_argument("--index", help="use this file as the new index, whole")
    args = parser.parse_args()
    source, sink = sys.stdin.buffer, sys.stdout.buffer

    header = read_exactly(source, BLOCK)
    name = header[:100].rstrip(b"\0").decode()
    if name != INDEX or header[156:157] not in (b"0", b"\0") or header[257:262] != b"ustar":
        raise SystemExit(f"the first entry is {name!r}, not a plain {INDEX}")
    size = int(header[124:136].rstrip(b"\0 "), 8)
    padded = -(-size // BLOCK) * BLOCK
    content = read_exactly(source, padded)[:size]

    if args.index:
        with open(args.index, "rb") as replacement:
            new = replacement.read()
    else:
        index = yaml.load(content, Loader=Loader)       # noqa: S506 - a SafeLoader subclass
        new = yaml.dump(edited(index, args), Dumper=Dumper, default_flow_style=False,
                        sort_keys=False).encode()

    out = header_for(header, len(new)) + new + bytes(-len(new) % BLOCK)
    while out:
        sink.write(out)
        out = source.read(1 << 20)
    sink.flush()


if __name__ == "__main__":
    main()
