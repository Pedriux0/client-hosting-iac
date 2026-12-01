"""Estimate the monthly bill from the Terraform code, and fail above the approved ceiling.

Reads the .tf files only: no AWS credentials, no state, nothing applied.
Prices come from docs/cost-prices.json (each with its source and date); the
ceiling comes from docs/cost-approved.json. See docs/cost.md for what the
estimate covers and what it doesn't.

Usage:
  python scripts/cost_check.py [--prices FILE] [--approved FILE] DIR [DIR ...]
Exit code 0 = within the ceiling, 1 = over the ceiling or the estimate is incomplete.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass

from tfparse import Module, Resource, blocks, count_of, load, referenced


@dataclass
class Line:
    address: str
    item: str
    quantity: float
    unit: str
    price_key: str
    unit_usd: float | None = None

    @property
    def monthly(self) -> float:
        return (self.unit_usd or 0.0) * self.quantity


class Estimate:
    def __init__(self, module: Module, prices: dict, hours: float):
        self.module = module
        self.prices = prices
        self.hours = hours
        self.lines: list[Line] = []
        self.problems: list[str] = []

    # -- helpers -------------------------------------------------------------
    def add(self, r: Resource, item: str, quantity: float, unit: str, key: str) -> None:
        price = self.prices.get(key)
        line = Line(r.address, item, quantity, unit, key, price["usd"] if price else None)
        if price is None:
            self.problems.append(
                f"{r.address}: no price for '{key}'. Add it to docs/cost-prices.json with its source and date."
            )
        self.lines.append(line)

    def value(self, r: Resource, name: str, default=None):
        v = self.module.resolve(r.attrs.get(name, default))
        if isinstance(v, str) and "${" in v:
            self.problems.append(f"{r.address}: can't work out '{name}' from the code ({v}).")
            return None
        return v

    def copies(self, r: Resource) -> int:
        n = count_of(self.module, r)
        if n is None:
            self.problems.append(f"{r.address}: can't work out its count ({r.attrs.get('count')}).")
            return 0
        return n

    def find(self, address: str) -> Resource | None:
        return next((x for x in self.module.resources if x.address == address), None)

    # -- resources -----------------------------------------------------------
    def load_balancers(self) -> None:
        for lb in self.module.of_type("aws_lb", "aws_alb"):
            n = self.copies(lb)
            if (self.value(lb, "load_balancer_type", "application") or "application") != "application":
                self.problems.append(f"{lb.address}: only Application Load Balancers are priced.")
                continue
            self.add(lb, "Application Load Balancer", n * self.hours, "hours", "alb.hour")
            if lb.attrs.get("internal") is True:
                continue
            # An internet-facing ALB holds one public IPv4 address per subnet (one per AZ).
            subnets = 0
            for address in referenced(lb.attrs.get("subnets")):
                subnet = self.find(address)
                subnets += self.copies(subnet) if subnet else 0
            if subnets == 0:
                self.problems.append(f"{lb.address}: can't count its subnets to price its public IPv4 addresses.")
            self.add(lb, f"public IPv4 ({subnets} subnets)", n * subnets * self.hours, "address-hours", "public_ipv4.hour")

    def servers(self, r: Resource, instances: int, instance_type, disks: list[dict], public_ip: bool, label: str) -> None:
        if instance_type:
            self.add(r, f"{instances} × {instance_type} ({label})", instances * self.hours, "instance-hours",
                     f"ec2.{instance_type}.hour")
        for disk in disks:
            size = self.module.resolve(disk.get("volume_size", 8))
            kind = self.module.resolve(disk.get("volume_type", "gp3"))
            self.add(r, f"{instances} × {size} GB {kind} disk", instances * float(size), "GB-months", f"ebs.{kind}.gb_month")
        if public_ip:
            self.add(r, f"{instances} × public IPv4", instances * self.hours, "address-hours", "public_ipv4.hour")

    def auto_scaling_groups(self) -> None:
        for asg in self.module.of_type("aws_autoscaling_group"):
            size = self.value(asg, "max_size")
            if size is None:
                continue
            templates = [t for b in blocks(asg.attrs.get("launch_template")) for t in referenced(b.get("id"))]
            lt = self.find(templates[0]) if templates else None
            if lt is None:
                self.problems.append(f"{asg.address}: can't find its launch template.")
                continue
            disks = [e for d in blocks(lt.attrs.get("block_device_mappings")) for e in blocks(d.get("ebs"))]
            public = any(n.get("associate_public_ip_address") is True for n in blocks(lt.attrs.get("network_interfaces")))
            self.servers(asg, int(size), self.value(lt, "instance_type"), disks, public, "max size")

    def instances(self) -> None:
        for vm in self.module.of_type("aws_instance"):
            disks = blocks(vm.attrs.get("root_block_device")) or [{}]
            public = vm.attrs.get("associate_public_ip_address") is True
            self.servers(vm, self.copies(vm), self.value(vm, "instance_type"), disks, public, "instance")

    def databases(self) -> None:
        for db in self.module.of_type("aws_db_instance"):
            n = self.copies(db)
            engine, cls = self.value(db, "engine"), self.value(db, "instance_class")
            multi = "multi_az." if self.value(db, "multi_az", False) is True else ""
            if engine and cls:
                self.add(db, f"RDS {engine} {cls}", n * self.hours, "instance-hours", f"rds.{engine}.{multi}{cls}.hour")
            size, kind = self.value(db, "allocated_storage"), self.value(db, "storage_type", "gp2")
            if size is not None:
                self.add(db, f"{size} GB {kind} storage", n * float(size), "GB-months", f"rds.{multi}{kind}.gb_month")

    def simple(self) -> None:
        for r in self.module.of_type("aws_nat_gateway"):
            self.add(r, "NAT gateway", self.copies(r) * self.hours, "hours", "nat_gateway.hour")
        for r in self.module.of_type("aws_kms_key"):
            self.add(r, "KMS customer managed key", self.copies(r), "keys", "kms.key.month")
        for r in self.module.of_type("aws_secretsmanager_secret"):
            self.add(r, "Secrets Manager secret", self.copies(r), "secrets", "secretsmanager.secret.month")
        for r in self.module.of_type("aws_wafv2_web_acl"):
            n = self.copies(r)
            self.add(r, "WAF web ACL", n, "web ACLs", "waf.web_acl.month")
            self.add(r, "WAF rules", n * len(blocks(r.attrs.get("rule"))), "rules", "waf.rule.month")

    def run(self) -> "Estimate":
        self.load_balancers()
        self.auto_scaling_groups()
        self.instances()
        self.databases()
        self.simple()
        return self

    @property
    def total(self) -> float:
        return round(sum(l.monthly for l in self.lines), 2)


def estimate(module: Module, prices_doc: dict) -> Estimate:
    prices = prices_doc["prices"]
    return Estimate(module, prices, float(prices_doc.get("hours_per_month", 730))).run()


def evaluate(est: Estimate, ceiling) -> tuple[bool, str]:
    """(passed, message)."""
    if est.problems:
        return False, "The estimate is incomplete:\n" + "\n".join(f"  - {p}" for p in est.problems)
    if not isinstance(ceiling, (int, float)):
        return False, "No approved ceiling: set monthly_usd in docs/cost-approved.json."
    if est.total > ceiling:
        return False, f"Estimated ${est.total:.2f}/month is over the approved ceiling of ${ceiling:.2f}/month."
    return True, f"Estimated ${est.total:.2f}/month is within the approved ceiling of ${ceiling:.2f}/month."


def report(est: Estimate, ceiling, message: str) -> str:
    rows = ["| Resource | Item | Quantity | Unit price | Monthly |", "|---|---|---:|---:|---:|"]
    for l in sorted(est.lines, key=lambda l: -l.monthly):
        price = f"${l.unit_usd:g}" if l.unit_usd is not None else "**missing**"
        rows.append(f"| `{l.address}` | {l.item} | {l.quantity:g} {l.unit} | {price} | ${l.monthly:.2f} |")
    rows.append(f"| **Total** | | | | **${est.total:.2f}** |")
    head = f"### Cost gate\n\n{message}\n\nOn-demand list prices for us-east-1, no free tier or credits. Ceiling: " + (
        f"${ceiling:.2f}/month." if isinstance(ceiling, (int, float)) else "not set.")
    return head + "\n\n" + "\n".join(rows) + "\n\nNot included: data transfer, LCUs, WAF requests, API calls, backups beyond the free allowance. See docs/cost.md.\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prices", default="docs/cost-prices.json")
    ap.add_argument("--approved", default="docs/cost-approved.json")
    ap.add_argument("dirs", nargs="*", default=["persistent", "ephemeral"])
    args = ap.parse_args(argv)

    with open(args.prices) as fh:
        prices_doc = json.load(fh)
    with open(args.approved) as fh:
        ceiling = json.load(fh).get("monthly_usd")

    est = estimate(load(*args.dirs), prices_doc)
    passed, message = evaluate(est, ceiling)
    text = report(est, ceiling, message)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(text)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
