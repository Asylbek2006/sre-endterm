output "swarm_manager_public_ip" {
  description = "Public IP address of the Docker Swarm manager node"
  value       = aws_instance.swarm_manager_node.public_ip
}

output "swarm_manager_private_ip" {
  description = "Private IP address of the Docker Swarm manager node"
  value       = aws_instance.swarm_manager_node.private_ip
}

output "swarm_worker_public_ips" {
  description = "Public IP addresses of all Docker Swarm worker nodes"
  value       = aws_instance.swarm_worker_nodes[*].public_ip
}

output "database_node_private_ip" {
  description = "Private IP address of the database node"
  value       = aws_instance.database_node.private_ip
}

output "monitoring_node_public_ip" {
  description = "Public IP address of the monitoring node"
  value       = aws_instance.monitoring_node.public_ip
}

output "prometheus_url" {
  description = "URL to access Prometheus"
  value       = "http://${aws_instance.monitoring_node.public_ip}:9090"
}

output "grafana_url" {
  description = "URL to access Grafana dashboard"
  value       = "http://${aws_instance.monitoring_node.public_ip}:3000"
}

output "frontend_url" {
  description = "URL to access the frontend application"
  value       = "http://${aws_instance.swarm_manager_node.public_ip}"
}

output "ansible_inventory_content" {
  description = "Generated Ansible inventory for provisioned infrastructure"
  value = templatefile("${path.module}/inventory.tpl", {
    swarm_manager_ip = aws_instance.swarm_manager_node.public_ip
    swarm_worker_ips = aws_instance.swarm_worker_nodes[*].public_ip
    database_ip      = aws_instance.database_node.private_ip
    monitoring_ip    = aws_instance.monitoring_node.public_ip
  })
  sensitive = false
}

output "vpc_id" {
  description = "ID of the created VPC"
  value       = aws_vpc.sre_platform_vpc.id
}

output "total_provisioned_instances" {
  description = "Total number of EC2 instances provisioned"
  value       = 1 + (var.number_of_application_nodes - 1) + 1 + 1
}
