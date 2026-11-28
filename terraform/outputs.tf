output "backup_bucket_name" {
  value = aws_s3_bucket.backups.bucket
}

output "restic_repository" {
  description = "The restic repository ops/backup.sh uses by default (override with RESTIC_REPOSITORY in .env.backup)"
  value       = "s3:s3.${var.aws_region}.amazonaws.com/${aws_s3_bucket.backups.bucket}/restic"
}
