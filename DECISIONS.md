# Decisions

Why the infrastructure is built the way it is. Each section covers what was decided, why, and what it costs. The roadmap and per-phase status are in [PHASES.md](PHASES.md).

## 1. Split the stack into a persistent layer and an ephemeral layer

**What:** Resources live in two Terraform layers with separate state. `persistent/` holds what stays up (VPC, subnets, security groups, KMS key, Secrets Manager secret, ALB, ACM certificate, WAF). `ephemeral/` holds the resources that charge while they run, such as the RDS database, and can be destroyed after each session.

**Why:** Destroying only the billable layer saves money, and re-creating it is faster because the network and certificate don't have to be rebuilt each time.

**Trade-off:** The layers must be applied in order: `persistent` first, then `ephemeral`, which reads its outputs through `terraform_remote_state`. Until `persistent` is applied, `plan` fails in `ephemeral`.

## 2. Private subnets have no route to the internet, and no NAT gateway yet

**What:** Public subnets are associated with a route table that sends traffic to the internet gateway. Private subnets use a route table with no internet gateway route. A NAT gateway is not created for now.

**Why:** Nothing in a private subnet can be reached from the internet, whatever the firewall rules say. Leaving out the NAT gateway avoids its cost (about $32 a month, see [PHASES.md](PHASES.md)).

**Trade-off:** Resources in private subnets can't reach the internet on their own. A NAT gateway can be added later, or VPC endpoints for the specific AWS services needed.

## 3. Validate the ACM certificate with a CNAME record, not a delegated subdomain

**What:** The TLS certificate is requested from ACM in Terraform and validated through a DNS CNAME record created at Hostinger.

**Why:** Delegating a subdomain to AWS needs custom NS records, which Hostinger did not allow. A CNAME record is something Hostinger does support.

**Trade-off:** DNS stays at Hostinger, so the validation record is added there rather than managed by Terraform.

## 4. Keep everything in us-east-1

**What:** All resources and the state backend use a single region, `us-east-1`.

**Why:** Billing is easier to control and review when everything is in one region.

**Trade-off:** There is no multi-region failover. Resilience comes from using two availability zones within the region.

## 5. Keep variables in their own files

**What:** Each layer declares its inputs in `variables.tf`, separate from the resource files.

**Why:** Inputs are easier to find and review. The same cleanup fixed several typos, such as the misspelled internet gateway resource name.

**Trade-off:** None significant.

## 6. Move Terraform state to HCP Terraform (planned)

**What:** State is stored today in a self-managed S3 backend with native locking. The plan (Phase 8 in [PHASES.md](PHASES.md)) is to connect the layers to HCP Terraform, signed in with GitHub.

**Why:** HCP Terraform makes runs and state easier to track, and makes it easier to integrate with other services.

**Trade-off:** Building the S3 backend first takes longer, but it shows what the managed service does underneath, and the migration itself shows how to move foundational infrastructure without losing state.

## Working practices

These came out of debugging the project. They are about how the work is done, not about the infrastructure itself.

- **Keep branches until the work is merged.** A branch with notes was deleted by mistake during debugging, and those notes were lost. Branches now stay until their work is done, and the reasoning goes into commit messages.
- **One SSH config entry per GitHub account.** With more than one GitHub account and SSH key on the same machine, an SSH config file picks the right key for each account, instead of switching keys by hand every time.
