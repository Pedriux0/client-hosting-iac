# Cost gate

Every pull request gets a monthly cost **estimate** worked out from the Terraform code. If the estimate is over the approved ceiling, the pull request fails. The breakdown appears in the job summary on the pull request's Checks tab.

It needs no AWS account: it reads the `.tf` files, and the prices come from AWS's public price lists.

## How it works

1. `scripts/cost_check.py` reads `persistent/` and `ephemeral/` and finds the billable resources.
2. It multiplies each one by its price from [`cost-prices.json`](cost-prices.json). Every price there records its source and the date it was read.
3. It compares the total with the ceiling in [`cost-approved.json`](cost-approved.json).

The check fails, with a message saying why, if:
- the estimate is over the ceiling,
- a billable resource has no price in `cost-prices.json` (it never guesses a price),
- or a value it needs can't be worked out from the code.

## What the estimate covers

| Resource | How it's priced |
|---|---|
| Application Load Balancer | hours in a month (730) |
| Public IPv4 addresses | one per load balancer subnet, plus one per web instance |
| EC2 instances | the Auto Scaling group's **maximum** size, so the estimate is the worst case |
| EBS disks | GB per instance |
| RDS | instance hours plus allocated storage |
| NAT gateways | hours (no price yet, so adding one fails the check until a price is added) |
| KMS keys, Secrets Manager secrets | per key and per secret, per month |
| WAF | per web ACL and per rule, per month |

## What it doesn't cover

- **Data transfer** out to the internet and between AZs.
- **Usage-based charges:** load balancer capacity units (LCUs), WAF requests, KMS and Secrets Manager API calls, ECR storage, CloudWatch.
- **Backups and snapshots** beyond the database's allocated storage.
- **Free tier and credits:** prices are on-demand list prices. An account with free tier or credits pays less.
- **Taxes.**

It's an estimate of what the code would cost if applied as written, not a bill. Nothing in this repository is applied.

## Changing a price or the ceiling

- **Price:** update `usd`, `source` and `date` together in `cost-prices.json`.
- **Ceiling:** change `monthly_usd` and `reason` in `cost-approved.json` in a pull request, so the change is reviewed like any other.
