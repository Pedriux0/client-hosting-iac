variable "aws_region" {
  description = "AWS region for resources"
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Resourcs prefix"
  type        = string
  default     = "client-hosting"
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}
#DNS 
variable "domain_name" {
  description = "Domain name for the app"
  type        = string
  default     = "app.daily-bugglespiderman.com"
}

#Db name 

variable "db_name" {
  description = "Database Name"
  type        = string
  default     = "clienthosting"
}

#Db username

variable "db_username" {
  description = "db username"
  type        = string
  default     = "dbadmin"
}