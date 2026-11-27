terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]
}

locals {
  global_prefix = "${var.aws_account_id}-${var.project}" # S3 bucket (globally scoped)
  scoped_prefix = var.project                            # IAM user (account-scoped)
}

# ---------------------------------------------------------------------------
# S3 — encrypted nightly backups (spec 12). restic encrypts client-side; SSE is
# defence in depth. Versioned and private.
# ---------------------------------------------------------------------------

resource "aws_s3_bucket" "backups" {
  bucket = "${local.global_prefix}-backups"

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "backups" {
  bucket = aws_s3_bucket.backups.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "backups" {
  bucket                  = aws_s3_bucket.backups.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "backups" {
  bucket = aws_s3_bucket.backups.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

# Lifecycle applies to NONCURRENT versions only. Never expire current objects in a
# restic repository — that deletes pack files snapshots still reference. Snapshot
# retention (~90 days) is `restic forget` in ops/backup.sh; this rule is what makes
# a deletion (by restic prune, or by a leaked key) recoverable for 90 days.
resource "aws_s3_bucket_lifecycle_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id

  rule {
    id     = "expire-noncurrent-versions"
    status = "Enabled"
    filter {}

    noncurrent_version_expiration {
      noncurrent_days = var.backup_noncurrent_retention_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.backups]
}

data "aws_iam_policy_document" "backups_bucket" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.backups.arn,
      "${aws_s3_bucket.backups.arn}/*",
    ]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "backups" {
  bucket = aws_s3_bucket.backups.id
  policy = data.aws_iam_policy_document.backups_bucket.json

  depends_on = [aws_s3_bucket_public_access_block.backups]
}

# ---------------------------------------------------------------------------
# IAM — the host's restic credentials (spec 12: dedicated user, this bucket only).
#
# restic needs more than the spec's PutObject + ListBucket: it reads its own
# config/index/locks (GetObject) and removes lock files and pruned packs
# (DeleteObject). Versioning above keeps every deleted object for 90 days, and
# this user cannot touch versions (no s3:DeleteObjectVersion), so a compromised
# host still can't destroy backup history. See CHANGELOG.
# ---------------------------------------------------------------------------

resource "aws_iam_user" "restic" {
  name = "${local.scoped_prefix}-restic"
}

data "aws_iam_policy_document" "restic" {
  statement {
    sid       = "ListBucket"
    effect    = "Allow"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [aws_s3_bucket.backups.arn]
  }

  statement {
    sid       = "ReadWriteObjects"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.backups.arn}/*"]
  }
}

resource "aws_iam_user_policy" "restic" {
  name   = "${local.scoped_prefix}-restic-policy"
  user   = aws_iam_user.restic.name
  policy = data.aws_iam_policy_document.restic.json
}

# The secret lands in Terraform state (private, encrypted, versioned state bucket)
# — the same trade-off this account's other repos accept for one-command deploys.
# Rotate with: terraform apply -replace=aws_iam_access_key.restic
resource "aws_iam_access_key" "restic" {
  user = aws_iam_user.restic.name
}
