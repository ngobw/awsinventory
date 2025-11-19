#!/usr/bin/env python3
"""Collects an inventory of AWS resources and writes them to disk.

The script is intentionally light-weight so that it can be executed from a
GitLab CI job.  It relies on boto3 and the AWS credentials that are already
present in the job environment (for example via the GitLab managed variables
`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_DEFAULT_REGION`).
"""
from __future__ import annotations

import argparse
import json
import logging
import pathlib
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Sequence

import boto3
from botocore.exceptions import BotoCoreError, ClientError


LOG = logging.getLogger(__name__)


@dataclass
class InventoryDocument:
    """Container for the final inventory payload."""

    generated_at: str
    regions: Sequence[str]
    services: Sequence[str]
    resources: Dict[str, List[Dict[str, object]]]

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True)


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Collect a resource inventory from the configured AWS account.",
    )
    parser.add_argument(
        "--regions",
        nargs="*",
        default=[],
        help=(
            "Regions to scan. If omitted, every region that supports EC2 will "
            "be queried."
        ),
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Optional named AWS credential profile to use.",
    )
    parser.add_argument(
        "--output",
        default="artifacts/aws-inventory.json",
        help="Path to the file that will store the resulting JSON document.",
    )
    parser.add_argument(
        "--services",
        nargs="*",
        choices=["ec2", "rds", "s3", "lambda"],
        default=["ec2", "rds", "s3", "lambda"],
        help="Optional subset of services to include in the inventory.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Log verbosity.",
    )
    return parser.parse_args(argv)


def resolve_regions(session: boto3.session.Session, requested: Sequence[str]) -> List[str]:
    if requested:
        return list(dict.fromkeys(requested))
    # We use the EC2 service because it is available in every AWS partition and
    # provides a fast way to retrieve the list of regions.
    return session.get_available_regions("ec2")


def collect_ec2(session: boto3.session.Session, region: str) -> List[Dict[str, object]]:
    client = session.client("ec2", region_name=region)
    instances: List[Dict[str, object]] = []
    paginator = client.get_paginator("describe_instances")
    for page in paginator.paginate():
        for reservation in page.get("Reservations", []):
            for instance in reservation.get("Instances", []):
                instances.append(
                    {
                        "region": region,
                        "instance_id": instance.get("InstanceId"),
                        "instance_type": instance.get("InstanceType"),
                        "state": instance.get("State", {}).get("Name"),
                        "launch_time": instance.get("LaunchTime"),
                        "tags": instance.get("Tags", []),
                    }
                )
    LOG.debug("Collected %s EC2 instances in %s", len(instances), region)
    return instances


def collect_rds(session: boto3.session.Session, region: str) -> List[Dict[str, object]]:
    client = session.client("rds", region_name=region)
    instances: List[Dict[str, object]] = []
    paginator = client.get_paginator("describe_db_instances")
    for page in paginator.paginate():
        for instance in page.get("DBInstances", []):
            instances.append(
                {
                    "region": region,
                    "db_instance_identifier": instance.get("DBInstanceIdentifier"),
                    "engine": instance.get("Engine"),
                    "engine_version": instance.get("EngineVersion"),
                    "instance_class": instance.get("DBInstanceClass"),
                    "status": instance.get("DBInstanceStatus"),
                }
            )
    LOG.debug("Collected %s RDS instances in %s", len(instances), region)
    return instances


def collect_lambda(session: boto3.session.Session, region: str) -> List[Dict[str, object]]:
    client = session.client("lambda", region_name=region)
    functions: List[Dict[str, object]] = []
    paginator = client.get_paginator("list_functions")
    for page in paginator.paginate():
        for function in page.get("Functions", []):
            functions.append(
                {
                    "region": region,
                    "function_name": function.get("FunctionName"),
                    "runtime": function.get("Runtime"),
                    "memory_size": function.get("MemorySize"),
                    "timeout": function.get("Timeout"),
                    "last_modified": function.get("LastModified"),
                }
            )
    LOG.debug("Collected %s Lambda functions in %s", len(functions), region)
    return functions


def collect_s3(session: boto3.session.Session) -> List[Dict[str, object]]:
    client = session.client("s3")
    buckets: List[Dict[str, object]] = []
    response = client.list_buckets()
    for bucket in response.get("Buckets", []):
        buckets.append(
            {
                "name": bucket.get("Name"),
                "creation_date": bucket.get("CreationDate"),
            }
        )
    LOG.debug("Collected %s S3 buckets", len(buckets))
    return buckets


SERVICE_COLLECTORS = {
    "ec2": collect_ec2,
    "rds": collect_rds,
    "lambda": collect_lambda,
}


@dataclass
class CollectionResult:
    name: str
    items: List[Dict[str, object]]


def collect_service(
    session: boto3.session.Session,
    service: str,
    regions: Iterable[str],
) -> CollectionResult:
    collector = SERVICE_COLLECTORS.get(service)
    if not collector:
        raise ValueError(f"Unsupported service '{service}'")

    items: List[Dict[str, object]] = []
    for region in regions:
        LOG.info("Collecting %s inventory in %s", service.upper(), region)
        try:
            items.extend(collector(session, region))
        except (ClientError, BotoCoreError) as exc:
            LOG.error("Failed to collect %s inventory in %s: %s", service, region, exc)
    return CollectionResult(service, items)


def build_inventory_document(
    session: boto3.session.Session,
    regions: Sequence[str],
    services: Sequence[str],
) -> InventoryDocument:
    resources: Dict[str, List[Dict[str, object]]] = {}

    for service in services:
        if service == "s3":
            LOG.info("Collecting S3 inventory")
            try:
                resources[service] = collect_s3(session)
            except (ClientError, BotoCoreError) as exc:
                LOG.error("Failed to collect S3 inventory: %s", exc)
                resources[service] = []
            continue

        result = collect_service(session, service, regions)
        resources[result.name] = result.items

    generated_at = datetime.now(timezone.utc).isoformat()
    return InventoryDocument(
        generated_at=generated_at,
        regions=regions,
        services=services,
        resources=resources,
    )


def ensure_output_directory(path: pathlib.Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level))

    session = boto3.session.Session(profile_name=args.profile)
    regions = resolve_regions(session, args.regions)

    LOG.info("Collecting resources from regions: %s", ", ".join(regions))
    LOG.info("Services enabled: %s", ", ".join(args.services))

    document = build_inventory_document(session, regions, args.services)

    output_path = pathlib.Path(args.output)
    ensure_output_directory(output_path)
    output_path.write_text(document.to_json())
    LOG.info("Inventory written to %s", output_path)
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main(sys.argv[1:]))
