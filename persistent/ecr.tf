# ECR repository for the web tier's container image.
# It lives in the persistent layer so images survive ephemeral destroy cycles
# (spec: container-web-tier, requirement 1).
resource "aws_ecr_repository" "web" {
  name                 = "${var.project_name}-web"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  tags = { Name = "${var.project_name}-web" }
}
