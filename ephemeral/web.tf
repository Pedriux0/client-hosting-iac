# Web tier: EC2 instances that pull the container image from ECR and serve it
# on port 80 behind the load balancer (spec: container-web-tier).
#
# Instances sit in the public subnets because the private ones have no route
# out and there is no NAT gateway (DECISIONS.md, decision 2). They still accept
# traffic only from the load balancer's security group.

locals {
  persistent = data.terraform_remote_state.persistent.outputs
}

# Latest Amazon Linux 2023 AMI, published by AWS as a public SSM parameter.
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

# --- Least-privilege role: pull images from this one repository, nothing else.

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "ecr_pull" {
  # GetAuthorizationToken does not support resource-level permissions.
  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
    ]
    resources = [local.persistent.ecr_repository_arn]
  }
}

resource "aws_iam_role" "ecr_pull" {
  name               = "${var.project_name}-ecr-pull-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
  tags               = { Name = "${var.project_name}-ecr-pull-role" }
}

resource "aws_iam_role_policy" "ecr_pull" {
  name   = "${var.project_name}-ecr-pull"
  role   = aws_iam_role.ecr_pull.id
  policy = data.aws_iam_policy_document.ecr_pull.json
}

resource "aws_iam_instance_profile" "ecr_pull" {
  name = "${var.project_name}-ecr-pull-profile"
  role = aws_iam_role.ecr_pull.name
  tags = { Name = "${var.project_name}-ecr-pull-profile" }
}

# --- Launch template and Auto Scaling group

resource "aws_launch_template" "web" {
  name          = "${var.project_name}-web"
  image_id      = data.aws_ssm_parameter.al2023.value
  instance_type = var.web_instance_type

  iam_instance_profile {
    arn = aws_iam_instance_profile.ecr_pull.arn
  }

  network_interfaces {
    associate_public_ip_address = true
    security_groups             = [local.persistent.web_security_group_id]
  }

  # IMDSv2 only: instance credentials can't be read through a simple GET.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 8
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  user_data = base64encode(templatefile("${path.module}/user_data.sh.tftpl", {
    region         = var.aws_region
    repository_url = local.persistent.ecr_repository_url
    image_tag      = var.web_image_tag
  }))

  tag_specifications {
    resource_type = "instance"
    tags          = { Name = "${var.project_name}-web" }
  }

  tags = { Name = "${var.project_name}-web" }
}

resource "aws_autoscaling_group" "web" {
  name                      = "${var.project_name}-web"
  min_size                  = 1
  max_size                  = 2
  desired_capacity          = 1
  vpc_zone_identifier       = local.persistent.public_subnet_ids
  target_group_arns         = [local.persistent.target_group_arn]
  health_check_type         = "ELB"
  health_check_grace_period = 300

  launch_template {
    id      = aws_launch_template.web.id
    version = aws_launch_template.web.latest_version
  }

  tag {
    key                 = "Name"
    value               = "${var.project_name}-web"
    propagate_at_launch = true
  }
}
