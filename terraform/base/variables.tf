variable "name" {
  description = "Prefix for every resource name, in both layers. The demo layer reads it from here."
  type        = string
  # Not ci-remediator: the hand-built stack already owns ci-remediator-api and ci-remediator-worker.
  default = "ci-tf"
}

variable "region" {
  type    = string
  default = "us-west-1"
}

variable "log_retention_days" {
  description = "S3 deletes archived log zips after this many days."
  type        = number
  default     = 90
}
