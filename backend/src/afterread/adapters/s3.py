"""Private dev S3. Missing configuration only affects object operations."""

import json
import os
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

BUCKET = "afterread"


class StorageUnavailable(Exception):
    pass


class ObjectConflict(Exception):
    pass


@contextmanager
def storage():
    try:
        key = json.loads(Path(os.environ["AFTERREAD_S3_CONFIG"]).read_text(encoding="utf8"))[
            "identities"
        ][0]["credentials"][0]
        endpoint = os.environ["AFTERREAD_S3_ENDPOINT"]
        if not endpoint or not key["accessKey"] or not key["secretKey"]:
            raise StorageUnavailable
        client = boto3.session.Session().client(
            "s3", region_name="us-east-1", endpoint_url=endpoint,
            aws_access_key_id=key["accessKey"], aws_secret_access_key=key["secretKey"],
            config=Config(connect_timeout=2, read_timeout=20, retries={"total_max_attempts": 1},
                          s3={"addressing_style": "path"}, proxies={}),
        )
    except (OSError, KeyError, TypeError, ValueError, IndexError, BotoCoreError):
        raise StorageUnavailable from None
    try:
        with closing(client):
            yield client
    except (OSError, ClientError, BotoCoreError):
        raise StorageUnavailable from None


def read_object(client, key: str, size: int, digest: str) -> bytes:
    response = client.get_object(Bucket=BUCKET, Key=key)
    with closing(response["Body"]) as stream:
        data = stream.read(size + 1)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ObjectConflict
    return data


def put_immutable(client, key: str, data: bytes, media_type: str, digest: str) -> None:
    # A previous attempt may have written the object before its DB transaction failed.
    try:
        read_object(client, key, len(data), digest)
        return
    except ClientError as error:
        if error.response["Error"]["Code"] != "NoSuchKey":
            raise
    try:
        client.put_object(Bucket=BUCKET, Key=key, Body=data, ContentType=media_type, IfNoneMatch="*")
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
    read_object(client, key, len(data), digest)


def remove_objects(client, *keys: str) -> None:
    for key in keys:
        client.delete_object(Bucket=BUCKET, Key=key)
