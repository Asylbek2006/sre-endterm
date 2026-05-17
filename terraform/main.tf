terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = var.project_name
      Environment = var.environment
      ManagedBy   = "Terraform"
    }
  }
}

data "aws_ami" "ubuntu_22_04_latest" {
  most_recent = true
  owners      = ["099720109477"]
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-amd64-server-*"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_vpc" "sre_platform_vpc" {
  cidr_block           = var.vpc_cidr_block
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags = {
    Name = "${var.project_name}-vpc"
  }
}

resource "aws_internet_gateway" "sre_platform_internet_gateway" {
  vpc_id = aws_vpc.sre_platform_vpc.id
  tags = {
    Name = "${var.project_name}-igw"
  }
}

resource "aws_subnet" "sre_public_subnet" {
  vpc_id                  = aws_vpc.sre_platform_vpc.id
  cidr_block              = var.public_subnet_cidr_block
  map_public_ip_on_launch = true
  availability_zone       = "${var.aws_region}a"
  tags = {
    Name = "${var.project_name}-public-subnet"
    Tier = "public"
  }
}

resource "aws_subnet" "sre_private_subnet" {
  vpc_id            = aws_vpc.sre_platform_vpc.id
  cidr_block        = var.private_subnet_cidr_block
  availability_zone = "${var.aws_region}b"
  tags = {
    Name = "${var.project_name}-private-subnet"
    Tier = "private"
  }
}

resource "aws_route_table" "sre_public_route_table" {
  vpc_id = aws_vpc.sre_platform_vpc.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.sre_platform_internet_gateway.id
  }
  tags = {
    Name = "${var.project_name}-public-rt"
  }
}

resource "aws_route_table_association" "sre_public_subnet_route_association" {
  subnet_id      = aws_subnet.sre_public_subnet.id
  route_table_id = aws_route_table.sre_public_route_table.id
}

resource "aws_security_group" "application_nodes_security_group" {
  name        = "${var.project_name}-app-sg"
  description = "Security group for application nodes running microservices"
  vpc_id      = aws_vpc.sre_platform_vpc.id

  ingress {
    description = "Allow SSH access"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.allowed_ssh_cidr_blocks
  }

  ingress {
    description = "Allow HTTP traffic for frontend"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "Allow API gateway access"
    from_port   = 5000
    to_port     = 5006
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }

  ingress {
    description = "Allow Docker Swarm management port"
    from_port   = 2377
    to_port     = 2377
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }

  ingress {
    description = "Allow Docker Swarm node communication"
    from_port   = 7946
    to_port     = 7946
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }

  ingress {
    description = "Allow Docker overlay network"
    from_port   = 4789
    to_port     = 4789
    protocol    = "udp"
    cidr_blocks = ["10.0.0.0/8"]
  }

  egress {
    description = "Allow all outbound traffic"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-app-sg"
    Role = "application"
  }
}

resource "aws_security_group" "database_node_security_group" {
  name        = "${var.project_name}-db-sg"
  description = "Security group for database and cache nodes"
  vpc_id      = aws_vpc.sre_platform_vpc.id

  ingress {
    description     = "Allow PostgreSQL from application nodes"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.application_nodes_security_group.id]
  }

  ingress {
    description     = "Allow Redis from application nodes"
    from_port       = 6379
    to_port         = 6379
    protocol        = "tcp"
    security_groups = [aws_security_group.application_nodes_security_group.id]
  }

  ingress {
    description = "Allow SSH access"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.allowed_ssh_cidr_blocks
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-db-sg"
    Role = "database"
  }
}

resource "aws_security_group" "monitoring_node_security_group" {
  name        = "${var.project_name}-monitoring-sg"
  description = "Security group for monitoring nodes (Prometheus and Grafana)"
  vpc_id      = aws_vpc.sre_platform_vpc.id

  ingress {
    description = "Allow SSH access"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.allowed_ssh_cidr_blocks
  }

  ingress {
    description = "Allow Prometheus access"
    from_port   = 9090
    to_port     = 9090
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "Allow Grafana access"
    from_port   = 3000
    to_port     = 3000
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-monitoring-sg"
    Role = "monitoring"
  }
}

resource "aws_instance" "swarm_manager_node" {
  ami                    = data.aws_ami.ubuntu_22_04_latest.id
  instance_type          = var.application_node_instance_type
  subnet_id              = aws_subnet.sre_public_subnet.id
  key_name               = var.ec2_key_pair_name
  vpc_security_group_ids = [aws_security_group.application_nodes_security_group.id]

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
  }

  user_data = <<-EOF
    #!/bin/bash
    apt-get update -y
    apt-get install -y curl git
    curl -fsSL https://get.docker.com | bash
    usermod -aG docker ubuntu
    systemctl enable docker
    systemctl start docker
  EOF

  tags = {
    Name = "${var.project_name}-swarm-manager"
    Role = "swarm-manager"
  }
}

resource "aws_instance" "swarm_worker_nodes" {
  count                  = var.number_of_application_nodes - 1
  ami                    = data.aws_ami.ubuntu_22_04_latest.id
  instance_type          = var.application_node_instance_type
  subnet_id              = aws_subnet.sre_public_subnet.id
  key_name               = var.ec2_key_pair_name
  vpc_security_group_ids = [aws_security_group.application_nodes_security_group.id]

  root_block_device {
    volume_size = 20
    volume_type = "gp3"
  }

  user_data = <<-EOF
    #!/bin/bash
    apt-get update -y
    apt-get install -y curl
    curl -fsSL https://get.docker.com | bash
    usermod -aG docker ubuntu
    systemctl enable docker
    systemctl start docker
  EOF

  tags = {
    Name = "${var.project_name}-swarm-worker-${count.index + 1}"
    Role = "swarm-worker"
  }
}

resource "aws_instance" "database_node" {
  ami                    = data.aws_ami.ubuntu_22_04_latest.id
  instance_type          = var.database_node_instance_type
  subnet_id              = aws_subnet.sre_private_subnet.id
  key_name               = var.ec2_key_pair_name
  vpc_security_group_ids = [aws_security_group.database_node_security_group.id]

  root_block_device {
    volume_size = 50
    volume_type = "gp3"
  }

  tags = {
    Name = "${var.project_name}-database-node"
    Role = "database"
  }
}

resource "aws_instance" "monitoring_node" {
  ami                    = data.aws_ami.ubuntu_22_04_latest.id
  instance_type          = var.monitoring_node_instance_type
  subnet_id              = aws_subnet.sre_public_subnet.id
  key_name               = var.ec2_key_pair_name
  vpc_security_group_ids = [aws_security_group.monitoring_node_security_group.id]

  root_block_device {
    volume_size = 20
    volume_type = "gp3"
  }

  user_data = <<-EOF
    #!/bin/bash
    apt-get update -y
    apt-get install -y curl docker.io
    systemctl enable docker
    systemctl start docker
  EOF

  tags = {
    Name = "${var.project_name}-monitoring-node"
    Role = "monitoring"
  }
}
