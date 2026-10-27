variable "name" {
  description = "Prefix for every resource name."
  type        = string
  default     = "ci-remediator"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "github_repository" {
  description = "owner/repo allowed to assume the deploy role. Never agent-demo-inventory."
  type        = string
  default     = "gavinnhh/ci-remediator-instructor"
}

variable "kubernetes_version" {
  type    = string
  default = "1.33"
}

variable "node_instance_type" {
  type    = string
  default = "t3.large"
}

variable "node_max_size" {
  description = "Upper bound on nodes. KEDA can ask for 10 worker Pods; this caps what actually fits."
  type        = number
  default     = 3
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_allowed_cidrs" {
  description = <<-EOT
    CIDRs allowed to reach Postgres from outside the VPC. Railway runs outside AWS
    and has no fixed egress IP on most plans, so the API cannot reach a private RDS.
    Empty keeps RDS private to the cluster. Adding Railway means opening this, which is a
    deliberate decision, not a default.
  EOT
  type        = list(string)
  default     = []
}

variable "log_retention_days" {
  description = "S3 deletes archived log zips after this many days."
  type        = number
  default     = 90
}
