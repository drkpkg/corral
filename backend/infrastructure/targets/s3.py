"""S3 and the servers that speak it."""

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.session import Session

from domains.backups.port import Entry, Field, MissingFile, Swept, TargetError, clean_path

_MISSING = {"404", "NoSuchKey", "NotFound"}


@contextmanager
def _errors(what: str):
    try:
        yield
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code in _MISSING:
            raise MissingFile(f"{what}: not found") from None
        message = error.response.get("Error", {}).get("Message", "")
        raise TargetError(f"{what}: {code} {message}".strip()) from None
    except (BotoCoreError, OSError) as error:
        raise TargetError(f"{what}: {type(error).__name__}: {error}") from None


class S3Target:
    FIELDS = (
        Field("endpoint", default="https://s3.amazonaws.com"),
        Field("region", default="us-east-1"),
        Field("bucket"),
        Field("access_key"),
        Field("secret_key", secret=True),
        Field("path_style", type="boolean", required=False, default=True),
        Field("allow_http", type="boolean", required=False, default=False),
        Field("ca", type="pem", required=False),
    )

    @staticmethod
    def insecure(settings: dict) -> bool:
        return urlsplit(settings["endpoint"]).scheme != "https"

    def __init__(self, settings: dict, prefix: str):
        parts = urlsplit(settings["endpoint"])
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise TargetError("endpoint: expected https://<host>[:<port>]")
        if parts.scheme == "http" and not settings.get("allow_http"):
            raise TargetError("endpoint: http is not encrypted; allow_http has to be set to use it")
        self._bucket = settings["bucket"]
        self._prefix = prefix
        self._ca = None
        if settings.get("ca"):
            self._ca = tempfile.NamedTemporaryFile("w", suffix=".pem")   # botocore takes a path
            self._ca.write(settings["ca"])
            self._ca.flush()
        try:
            self._client = Session().create_client(
                "s3", endpoint_url=settings["endpoint"], region_name=settings["region"],
                aws_access_key_id=settings["access_key"],
                aws_secret_access_key=settings["secret_key"],
                verify=self._ca.name if self._ca else True,
                config=Config(
                    connect_timeout=10, read_timeout=60, retries={"total_max_attempts": 3},
                    # Servers other than AWS refuse the checksum trailers newer SDKs add.
                    request_checksum_calculation="when_required",
                    response_checksum_validation="when_required",
                    s3={"addressing_style": "path" if settings.get("path_style") else "auto"}))
        except (BotoCoreError, ValueError) as error:
            raise TargetError(f"S3 settings: {error}") from None

    def _key(self, path: str) -> str:
        return f"{self._prefix}/{clean_path(path)}"

    def put(self, path: str, data: bytes) -> None:
        with _errors(f"put {path}"):
            self._client.put_object(Bucket=self._bucket, Key=self._key(path), Body=data)

    def get(self, path: str, start: int = 0, length: int | None = None) -> bytes:
        if length == 0:
            return b""
        extra = {}
        if start or length is not None:
            extra["Range"] = f"bytes={start}-{'' if length is None else start + length - 1}"
        with _errors(f"get {path}"):
            answer = self._client.get_object(Bucket=self._bucket, Key=self._key(path), **extra)
            return answer["Body"].read()

    def size(self, path: str) -> int:
        with _errors(f"size {path}"):
            answer = self._client.head_object(Bucket=self._bucket, Key=self._key(path))
            return answer["ContentLength"]

    def list(self, directory: str) -> Iterator[Entry]:
        with _errors(f"list {directory}"):
            pages = self._client.get_paginator("list_objects_v2").paginate(
                Bucket=self._bucket, Prefix=f"{self._key(directory)}/")
            for page in pages:
                for item in page.get("Contents", ()):
                    yield Entry(item["Key"].removeprefix(f"{self._prefix}/"), item["Size"])

    def delete(self, path: str) -> None:
        try:
            with _errors(f"delete {path}"):
                self._client.delete_object(Bucket=self._bucket, Key=self._key(path))
        except MissingFile:
            return

    def sweep(self, older_than: float, timeout: float) -> Swept:
        """A put is one request, and one that was cut leaves nothing (lab/README.md)."""
        return Swept(removed=0, kept=0)

    def close(self) -> None:
        self._client.close()
        if self._ca:
            self._ca.close()
