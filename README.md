# Client Hosting IaC

Reproducible, secured hosting for client websites on AWS, written in Terraform.

**Before:** every new client meant hand-building a VPS: provisioning, NGINX, SSL, firewall rules and deployment. It was slow, error-prone and different every time.
**After:** a complete, secured environment comes up from Terraform and can be torn down cleanly when it's idle.

> Status: work in progress. The code is written and `terraform validate` passes in both layers. Nothing has been applied yet. See [PHASES.md](PHASES.md) for the roadmap and [DECISIONS.md](DECISIONS.md) for the design decisions.

---

## Architecture

```mermaid
flowchart TB
    user(["Client browser"])
    dns["Hostinger DNS<br/>CNAME → ALB"]

    subgraph aws["AWS · us-east-1"]
        waf["WAFv2 Web ACL<br/>Common · KnownBadInputs · SQLi<br/>rate limit 2000 req / 5 min / IP"]
        acm["ACM certificate<br/>DNS validation"]

        subgraph vpc["VPC 10.0.0.0/16 · 2 AZs"]
            igw["Internet Gateway"]

            subgraph public["Public subnets 10.0.1.0/24 · 10.0.2.0/24"]
                alb["Application Load Balancer<br/>:80 → 301 HTTPS<br/>:443 TLS 1.3 → target group"]
                web["Web tier: Auto Scaling group<br/>1–2 × t3.micro · Docker<br/>inbound only from the ALB"]
            end

            subgraph private["Private subnets 10.0.11.0/24 · 10.0.12.0/24 · no internet route"]
                rds[("RDS MySQL 8.0<br/>db.t3.micro · encrypted")]
            end
        end

        kms["KMS customer-managed key"]
        sm["Secrets Manager<br/>DB credentials"]
        ecr["ECR repository<br/>scan on push · immutable tags"]
    end

    user --> dns --> igw --> waf --> alb
    acm -. TLS cert .-> alb
    alb -- "HTTP :80 (sg-web)" --> web
    web -- "MySQL :3306 (sg-db)" --> rds
    kms -. encrypts .-> rds
    kms -. encrypts .-> sm
    ecr -. "image pull (instance role)" .-> web
```

### Security groups (each tier only accepts the one in front of it)

| Tier | Security group | Inbound | Outbound |
|---|---|---|---|
| 1 · Edge | `alb-sg` | 443 from `0.0.0.0/0`, 80 from `0.0.0.0/0` (redirect to HTTPS only) | 80 → `web-sg` |
| 2 · Web | `web-sg` | 80 from `alb-sg` | 3306 → `db-sg`, 443 → internet (image pulls) |
| 3 · Data | `db-sg` | 3306 from `web-sg` | none |

Rules reference other security groups by ID rather than CIDR, so a tier is reachable only from the tier in front of it. RDS sits in private subnets with no route to the internet gateway, so it can't be reached from outside whatever the firewall rules say. The web instances sit in the public subnets so they can pull images without a NAT gateway, but `web-sg` accepts traffic only from `alb-sg`. CI enforces this: `scripts/public_ports_check.py` fails any pull request that opens anything except the load balancer to the internet.

---

## Lifecycle layers

The infrastructure is split by **lifecycle**: some resources should live forever, and others should only exist while you're using them.

```mermaid
flowchart LR
    subgraph bootstrap["bootstrap/ (local state, never destroyed)"]
        s3[("S3 bucket<br/>client-hosting-tfstate-*<br/>versioned · encrypted · native lock")]
    end

    subgraph persistent["persistent/ — always up"]
        p["VPC · subnets · IGW · route tables<br/>security groups<br/>KMS key · random_password · Secrets Manager<br/>ALB · target group · listeners · ACM<br/>WAF Web ACL + association<br/>ECR repository"]
    end

    subgraph ephemeral["ephemeral/ — destroyed when idle"]
        e["RDS subnet group · RDS instance<br/>web tier: launch template · ASG<br/>ECR pull role + instance profile"]
    end

    p -- "state: persistent/terraform.tfstate" --> s3
    e -- "state: ephemeral/terraform.tfstate" --> s3
    s3 -- "terraform_remote_state<br/>subnet IDs · SG IDs · KMS ARN · db_password<br/>target group · ECR repository" --> e
```

| Layer | What lives there | Why |
|---|---|---|
| `bootstrap/` | S3 state bucket | Its state is separate, so destroying an environment can never delete the backend that tracks it. |
| `persistent/` | Network, SGs, KMS, secrets, ALB, ACM, WAF, ECR | KMS keys have a 7-day deletion window and break destroy/recreate. The ALB's DNS name changes when it's recreated, which breaks the manual CNAME at Hostinger. |
| `ephemeral/` | RDS, web tier (launch template, Auto Scaling group, ECR pull role) | This is the compute that costs money. It is destroyed whenever the stack isn't being used. |

`ephemeral/` never references `persistent/` resources directly. It reads only these outputs through `data.terraform_remote_state.persistent`:

| Output | Used for |
|---|---|
| `private_subnet_ids` | RDS subnet group |
| `db_security_group_id` | RDS `vpc_security_group_ids` |
| `kms_key_arn` | RDS storage encryption |
| `db_password` *(sensitive)* | RDS master password |
| `public_subnet_ids` | Web tier Auto Scaling group |
| `web_security_group_id` | Web tier launch template |
| `target_group_arn` | Web tier Auto Scaling group |
| `ecr_repository_url`, `ecr_repository_arn` | Image pull in user data, ECR pull policy |

`persistent/` also exports `vpc_id`, `ecr_repository_name`, `alb_dns_name` and `acm_validation_record`, for DNS setup and image pushes.

---

## Repository layout

```
bootstrap/     S3 remote-state backend (own local state, not modified)
persistent/    acm.tf · alb.tf · ecr.tf · network.tf · secrets.tf · security-groups.tf · waf.tf
               outputs.tf · variables.tf · terraform.tf
ephemeral/     database.tf · web.tf · user_data.sh.tftpl · variables.tf · terraform.tf (backend + remote state)
app/           Dockerfile and static page for the web tier image
scripts/       CI checks that read the code only (no AWS credentials)
tests/         tests for those checks, with good and bad Terraform fixtures
.kiro/         specs (lifecycle-split, waf-protection, container-web-tier) and steering rules
PHASES.md      roadmap and per-phase status
DECISIONS.md   design decisions and trade-offs
```

---

## Usage

Requirements: Terraform ≥ 1.10 (for S3 native locking), AWS provider 5.42.0, and AWS credentials for `us-east-1`.

Apply **persistent first**, because ephemeral reads its outputs:

```bash
# 1. Long-lived layer
cd persistent
terraform init
terraform plan
terraform apply

# Add the ACM validation CNAME and the app CNAME at your DNS provider
terraform output acm_validation_record
terraform output alb_dns_name

# Build and push the web image (tags are immutable)
docker build -t "$(terraform output -raw ecr_repository_url):v1" ../app
aws ecr get-login-password | docker login --username AWS --password-stdin "$(terraform output -raw ecr_repository_url | cut -d/ -f1)"
docker push "$(terraform output -raw ecr_repository_url):v1"

# 2. Disposable layer
cd ../ephemeral
terraform init
terraform plan
terraform apply

# When idle: destroy only the expensive layer
terraform destroy
```

---

## Security

- Encryption at rest uses a customer-managed KMS key with rotation enabled, for both RDS and the secret.
- The DB password comes from `random_password` and is stored in Secrets Manager. It never appears in a `.tfvars` file or in git.
- RDS is never publicly accessible, and CI fails any pull request that changes that.
- Web instances use IMDSv2 only, encrypted disks, and a role that can only pull from the one ECR repository. No AWS keys are stored anywhere.
- WAFv2 sits in front of the ALB with three AWS managed rule groups and a per-IP rate limit.
- The ALB redirects HTTP to HTTPS, terminates TLS with policy `ELBSecurityPolicy-TLS13-1-2-2021-06`, and drops invalid header fields.
- `.tfstate`, `.tfvars` and `.terraform/` are git-ignored. Remote state is encrypted, and concurrent applies are prevented by S3 native locking.

## Cost

The code is the product: the infrastructure doesn't need to run all the time.

- **Cost gate in CI:** every pull request gets a monthly estimate from the code at list prices, and fails if it's over the approved ceiling. See [docs/cost.md](docs/cost.md).

- `ephemeral/` (RDS and the web tier) is destroyed whenever it isn't in use.
- The NAT gateway (about $32/month) is disabled by default. VPC endpoints are the planned cheaper option.
- RDS and EC2 use the smallest burstable sizes (`db.t3.micro`, `t3.micro`), with backup retention of 1 day.
- **These persistent resources cost money while they exist:** the ALB is billed hourly (roughly $16+/month plus public IPv4), and WAF is about $9/month for the Web ACL and 4 rules. Both are kept up on purpose so the DNS name stays stable and the edge stays protected. Destroy `persistent/` too if the project is paused for a long time.
- Billing alarms are set at $5 and $20.

## Roadmap

| Phase | | Status |
|---|---|---|
| 0 | Remote state (S3 + native locking) | ✅ |
| 1 | Networking (VPC, 2 AZs, public/private subnets) | ✅ |
| 2 | 3-tier SGs, KMS, RDS, Secrets Manager, ALB + ACM, WAF | 🔨 written, not applied |
| 3 | Containerization: ECR, Docker, EC2/ASG web tier | 🔨 written, not applied |
| 4 | Modules + dev/prod environments | |
| 5 | CI/CD: fmt/validate/tflint, public-ports check, secret scan | 🔨 in CI; plan needs AWS credentials |
| 6 | Observability: CloudWatch dashboards and alarms | |
| 7 | IAM Identity Center (short-lived credentials) | |
| 8 | Migration to HCP Terraform | |
| 9 | Documentation: DECISIONS.md and walkthrough | 🔨 DECISIONS.md written |
