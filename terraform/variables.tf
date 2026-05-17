variable "project_name" {
  description = "The name of the SRE platform project"
  type        = string
  default     = "sre-endterm-platform"
}

variable "environment" {
  description = "Deployment environment (development, staging, production)"
  type        = string
  default     = "production"
  validation {
    condition     = contains(["development", "staging", "production"], var.environment)
    error_message = "Environment must be one of: development, staging, production."
  }
}

variable "aws_region" {
  description = "AWS region where infrastructure will be provisioned"
  type        = string
  default     = "us-east-1"
}

variable "number_of_application_nodes" {
  description = "Number of EC2 instances for the application tier"
  type        = number
  default     = 3
  validation {
    condition     = var.number_of_application_nodes >= 2
    error_message = "At least 2 application nodes are required for high availability."
  }
}

variable "application_node_instance_type" {
  description = "EC2 instance type for application nodes"
  type        = string
  default     = "t3.medium"
}

variable "database_node_instance_type" {
  description = "EC2 instance type for database node"
  type        = string
  default     = "t3.large"
}

variable "monitoring_node_instance_type" {
  description = "EC2 instance type for monitoring node (Prometheus + Grafana)"
  type        = string
  default     = "t3.small"
}

variable "allowed_ssh_cidr_blocks" {
  description = "CIDR blocks allowed to SSH into instances"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "ec2_key_pair_name" {
  description = "Name of the EC2 key pair for SSH access"
  type        = string
  default     = "sre-platform-keypair"
}

variable "vpc_cidr_block" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "public_subnet_cidr_block" {
  description = "CIDR block for public subnet"
  type        = string
  default     = "10.0.1.0/24"
}

variable "private_subnet_cidr_block" {
  description = "CIDR block for private subnet"
  type        = string
  default     = "10.0.2.0/24"
}
