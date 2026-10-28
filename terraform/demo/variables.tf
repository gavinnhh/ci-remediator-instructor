# name and region come from the base layer, so the two layers cannot disagree.

variable "kubernetes_version" {
  type    = string
  default = "1.36"
}

variable "postgres_version" {
  description = "Major version. RDS picks the latest minor."
  type        = string
  default     = "18"
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_allowed_cidrs" {
  description = <<-EOT
    CIDRs allowed to reach Postgres. Railway runs outside AWS with no fixed egress IP, so the
    default is open, as on the hand-built stack. The 32-character password protects it.
  EOT
  type        = list(string)
  default     = ["0.0.0.0/0"]
}
