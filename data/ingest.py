"""Content-addressed raw batches and the warehouse ingestion checkpoint."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from snapshot_errors import InputRejected


BUCKET = os.getenv("RAW_BUCKET", "platform-raw")


def client():
    if os.getenv("PLATFORM_LIVE") == "1" and (
            not os.getenv("S3_ENDPOINT", "").startswith("https://") or not os.getenv("RAW_BUCKET", "").strip()):
        raise InputRejected("SOURCE_CONFIGURATION", "Set the HTTPS object storage endpoint and archive bucket")
    return boto3.client(
        "s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name=os.getenv("AWS_REGION", "us-east-1"),
        config=Config(connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 2},
                      s3={"addressing_style": "path"}),
    )


def ensure_bucket(s3, bucket):
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as error:
        if os.getenv("PLATFORM_LIVE") == "1" or error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        try:
            s3.create_bucket(Bucket=bucket)
        except ClientError as conflict:
            if conflict.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                raise


def checksum(stream, destination=None):
    digest = sha256()
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return digest.hexdigest()


def download(s3, prefix, category, digest, destination=None):
    key = f"{prefix}/{category}/{digest}"
    with closing(s3.get_object(Bucket=BUCKET, Key=key)["Body"]) as body:
        if checksum(body, destination) != digest:
            raise InputRejected("ARCHIVE_CHECKSUM", "Raw archive digest mismatch")


class Archive:
    def __init__(self, s3, workspace, dataset):
        self.s3 = s3
        self.prefix = f"{workspace}/{dataset}"
        self.parts = []
        ensure_bucket(s3, BUCKET)

    def _put(self, category, stream):
        stream.seek(0)
        digest = checksum(stream)
        stream.seek(0)
        key = f"{self.prefix}/{category}/{digest}"
        try:
            self.s3.put_object(Bucket=BUCKET, Key=key, Body=stream, IfNoneMatch="*")
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
        # An existing key is reusable only if the stored bytes actually match.
        download(self.s3, self.prefix, category, digest)
        return digest

    def add(self, name, stream, rows):
        digest = self._put("objects", stream)
        self.parts.append({"name": name, "sha256": digest, "rows": rows})

    def seal(self, coverage, mode, *, epoch=None, lower=None, upper=None):
        manifest = {
            "version": 1, "dataset": self.prefix, "mode": mode,
            "covered_from": coverage[0].isoformat(), "covered_to": coverage[1].isoformat(),
            "data_as_of": coverage[2].isoformat(), "epoch": str(epoch) if epoch else None,
            "lower": lower, "upper": upper, "parts": self.parts,
        }
        digest = self._put("manifests", BytesIO(json.dumps(manifest, sort_keys=True).encode()))
        return Batch(digest, coverage, mode, sum(part["rows"] for part in self.parts), epoch, lower, upper)


@dataclass(frozen=True)
class Batch:
    digest: str
    coverage: tuple
    mode: str
    rows: int
    epoch: UUID | None
    lower: int | None
    upper: int | None


def checkpoint(warehouse, dataset):
    return warehouse.execute("""
        SELECT source_epoch, upper_revision FROM metrics_pub.ingest_head
        JOIN metrics_pub.ingest_batch USING (workspace_slug, dataset_slug, ingest_digest)
        WHERE workspace_slug = %s AND dataset_slug = %s
        """, (dataset.workspace, dataset.key)).fetchone()


def record(warehouse, dataset, run_id, batch):
    # The caller holds the dataset lock and the transaction containing every ODS write.
    identity = (dataset.workspace, dataset.key, batch.digest)
    warehouse.execute("""
        INSERT INTO metrics_pub.ingest_batch
            (workspace_slug, dataset_slug, ingest_digest, mode, input_rows, source_epoch, lower_revision, upper_revision)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
        """, (*identity, batch.mode, batch.rows, batch.epoch, batch.lower, batch.upper))
    warehouse.execute("""
        INSERT INTO metrics_pub.ingest_head (workspace_slug, dataset_slug, ingest_digest)
        VALUES (%s, %s, %s) ON CONFLICT (workspace_slug, dataset_slug)
        DO UPDATE SET ingest_digest = EXCLUDED.ingest_digest
        """, identity)
    warehouse.execute("""
        UPDATE metrics_pub.pipeline_run SET phase = 'build', ingest_digest = %s, source_reference = %s
        WHERE id = %s
        """, (batch.digest, f"s3://{BUCKET}/{dataset.workspace}/{dataset.key}/manifests/{batch.digest}", run_id))


def extract(warehouse, dataset, run_id, resnapshot):
    if os.getenv("PLATFORM_LIVE") == "1":
        required = {
            "techops": ("TICKET_BUCKET", "TICKET_MANIFEST"),
            "retail": ("SOURCE_HOST", "SOURCE_DATABASE", "SOURCE_USER", "RETAIL_SOURCE_PASSWORD"),
        }
        if any(not os.getenv(key, "").strip() for key in required.get(dataset.workspace, ())):
            raise InputRejected("SOURCE_CONFIGURATION", "Missing live source settings")
    with closing(client()) as s3:
        archive = Archive(s3, dataset.workspace, dataset.key)
        previous = None if resnapshot else checkpoint(warehouse, dataset)
        with warehouse.transaction():
            batch = dataset.source.extract(warehouse, archive, previous)
            record(warehouse, dataset, run_id, batch)
    return batch
