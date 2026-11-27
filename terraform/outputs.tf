output "backup_bucket_name" {
  value = aws_s3_bucket.backups.bucket
}

output "restic_repository" {
  description = "RESTIC_REPOSITORY for .env.backup"
  value       = "s3:s3.${var.aws_region}.amazonaws.com/${aws_s3_bucket.backups.bucket}/restic"
}

output "restic_access_key_id" {
  description = "AWS_ACCESS_KEY_ID for .env.backup"
  value       = aws_iam_access_key.restic.id
}

output "restic_secret_access_key" {
  description = "AWS_SECRET_ACCESS_KEY for .env.backup — read with `terraform output -raw restic_secret_access_key`"
  value       = aws_iam_access_key.restic.secret
  sensitive   = true
}
