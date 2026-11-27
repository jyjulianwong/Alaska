variable "aws_region" {
  description = "AWS region for all resources"
  type        = string
  default     = "eu-west-2"
}

variable "aws_account_id" {
  description = "AWS account ID to deploy into — Terraform will refuse to apply if the active credentials resolve to a different account"
  type        = string
}

variable "project" {
  description = "Short project identifier used to namespace resource names"
  type        = string
  default     = "jyjulianwong-alaska"
}

variable "backup_noncurrent_retention_days" {
  description = "Days S3 keeps overwritten/deleted backup objects before expiring them (spec 12: 90). Snapshot retention itself is restic's, in ops/backup.sh."
  type        = number
  default     = 90
}
