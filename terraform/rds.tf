resource "random_password" "db" {
  length  = 32
  special = false # avoids URL-escaping it inside DATABASE_URL
}

resource "aws_db_subnet_group" "db" {
  name       = var.name
  subnet_ids = length(var.db_allowed_cidrs) > 0 ? module.vpc.public_subnets : module.vpc.private_subnets
}

resource "aws_security_group" "db" {
  name   = "${var.name}-db"
  vpc_id = module.vpc.vpc_id

  ingress {
    description     = "Worker Pods on the EKS nodes"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [module.eks.node_security_group_id]
  }

  dynamic "ingress" {
    for_each = length(var.db_allowed_cidrs) > 0 ? [1] : []
    content {
      description = "Outside the VPC, for example the Railway API"
      from_port   = 5432
      to_port     = 5432
      protocol    = "tcp"
      cidr_blocks = var.db_allowed_cidrs
    }
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_db_instance" "db" {
  identifier     = var.name
  engine         = "postgres"
  engine_version = "16"
  instance_class = var.db_instance_class

  allocated_storage     = 20
  max_allocated_storage = 100
  storage_encrypted     = true

  db_name  = "ci_remediator"
  username = "ci"
  password = random_password.db.result

  db_subnet_group_name   = aws_db_subnet_group.db.name
  vpc_security_group_ids = [aws_security_group.db.id]
  publicly_accessible    = length(var.db_allowed_cidrs) > 0

  backup_retention_period = 7

  # Teaching setup: destroy should not leave a snapshot behind or refuse to run.
  skip_final_snapshot = true
  deletion_protection = false
}
