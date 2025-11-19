# AWS Inventory Collector

This repository contains a small Python utility that queries an AWS account for
common resources and stores the inventory as JSON.  The script is intended to be
executed from a GitLab CI pipeline where the generated JSON file can be uploaded
as a job artifact.

## Features

* Enumerates EC2 instances, RDS instances, Lambda functions, and S3 buckets
* Supports scanning multiple regions in a single run
* Produces a single JSON document that includes metadata (timestamp, services,
  regions) making it easy to audit and diff across runs

## Requirements

* Python 3.9+
* boto3 (install via `pip install -r requirements.txt`)
* AWS credentials with permissions to call the following APIs: `ec2:Describe*`,
  `rds:Describe*`, `lambda:ListFunctions`, `s3:ListAllMyBuckets`

## Usage

```bash
pip install -r requirements.txt
python aws_inventory.py --regions us-east-1 us-west-2 --output artifacts/aws.json
```

If `--regions` is omitted the script uses the list of regions returned by the
EC2 API.  Credentials can be provided via the environment (the default for
GitLab CI) or by specifying an AWS profile with `--profile`.

## Sample GitLab CI job

```yaml
stages:
  - inventory

inventory:
  image: python:3.11
  stage: inventory
  before_script:
    - pip install -r requirements.txt
  script:
    - python aws_inventory.py --output artifacts/aws-inventory.json
  artifacts:
    name: "aws-inventory-${CI_COMMIT_SHORT_SHA}"
    paths:
      - artifacts/aws-inventory.json
```

The job assumes that the AWS credentials are stored in GitLab CI variables (for
example `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_DEFAULT_REGION`).
The JSON artifact can be downloaded from the pipeline to review the resources
that were present in the account during the run.
