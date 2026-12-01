"""Fail if anything except the load balancer is open to the internet.

Rules:
  * Only security groups attached to an internet-facing load balancer may
    accept traffic from 0.0.0.0/0 or ::/0, and only on port 443.
  * Port 80 is also allowed on the load balancer, but only when every port-80
    listener does nothing except redirect to HTTPS.
  * No RDS instance may set publicly_accessible = true.

Usage: python scripts/public_ports_check.py persistent ephemeral
Exit code 0 = pass, 1 = violations found.
"""

from __future__ import annotations

import sys

from tfparse import Module, blocks, load, referenced

OPEN = {"0.0.0.0/0", "::/0"}
LB_TYPES = ("aws_lb", "aws_alb")
LISTENER_TYPES = ("aws_lb_listener", "aws_alb_listener")


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _ports(rule: dict) -> tuple[int, int] | None:
    """(from, to) for a rule; None means all ports (protocol -1 or no ports)."""
    if str(rule.get("ip_protocol", rule.get("protocol", ""))) == "-1":
        return None
    lo, hi = rule.get("from_port"), rule.get("to_port")
    if lo is None or hi is None:
        return None
    return int(lo), int(hi)


def _open_ingress(module: Module) -> list[tuple[str, str, tuple[int, int] | None, str]]:
    """(security group address, rule address, ports, cidr) for every open ingress rule."""
    found = []
    for r in module.of_type("aws_vpc_security_group_ingress_rule"):
        for cidr in _as_list(r.attrs.get("cidr_ipv4")) + _as_list(r.attrs.get("cidr_ipv6")):
            if cidr in OPEN:
                for sg in referenced(r.attrs.get("security_group_id")) or {"<unknown>"}:
                    found.append((sg, r.address, _ports(r.attrs), cidr))
    for r in module.of_type("aws_security_group_rule"):
        if r.attrs.get("type") != "ingress":
            continue
        for cidr in _as_list(r.attrs.get("cidr_blocks")) + _as_list(r.attrs.get("ipv6_cidr_blocks")):
            if cidr in OPEN:
                for sg in referenced(r.attrs.get("security_group_id")) or {"<unknown>"}:
                    found.append((sg, r.address, _ports(r.attrs), cidr))
    for r in module.of_type("aws_security_group"):
        for rule in blocks(r.attrs.get("ingress")):
            for cidr in _as_list(rule.get("cidr_blocks")) + _as_list(rule.get("ipv6_cidr_blocks")):
                if cidr in OPEN:
                    found.append((r.address, f"{r.address} (inline ingress)", _ports(rule), cidr))
    return found


def _public_lb_groups(module: Module) -> tuple[set[str], set[str]]:
    """Security groups of internet-facing load balancers, and those load balancers."""
    groups, lbs = set(), set()
    for lb in module.of_type(*LB_TYPES):
        if lb.attrs.get("internal") is True:
            continue
        lbs.add(lb.address)
        groups |= referenced(lb.attrs.get("security_groups", []))
    return groups, lbs


def _port80_only_redirects(module: Module, lbs: set[str]) -> bool:
    listeners = [
        l for l in module.of_type(*LISTENER_TYPES)
        if referenced(l.attrs.get("load_balancer_arn")) & lbs and int(l.attrs.get("port", 0)) == 80
    ]
    if not listeners:
        return False
    for listener in listeners:
        actions = blocks(listener.attrs.get("default_action"))
        if not actions or any(a.get("type") != "redirect" for a in actions):
            return False
        for a in actions:
            for redirect in blocks(a.get("redirect")):
                if str(redirect.get("protocol", "")).upper() != "HTTPS":
                    return False
    return True


def check(module: Module) -> list[str]:
    errors: list[str] = []
    lb_groups, lbs = _public_lb_groups(module)
    allow_80 = _port80_only_redirects(module, lbs)

    for sg, rule, ports, cidr in _open_ingress(module):
        if sg not in lb_groups:
            errors.append(f"{rule}: {sg} is not a load balancer security group but accepts traffic from {cidr}")
            continue
        if ports is None:
            errors.append(f"{rule}: load balancer group {sg} is open to {cidr} on all ports")
        elif ports == (443, 443):
            continue
        elif ports == (80, 80) and allow_80:
            continue
        elif ports == (80, 80):
            errors.append(f"{rule}: port 80 is open to {cidr}, but the port-80 listener does not only redirect to HTTPS")
        else:
            errors.append(f"{rule}: load balancer group {sg} is open to {cidr} on ports {ports[0]}-{ports[1]}")

    for db in module.of_type("aws_db_instance"):
        if module.resolve(db.attrs.get("publicly_accessible")) is True:
            errors.append(f"{db.address}: publicly_accessible = true")
    return errors


def main(argv: list[str]) -> int:
    dirs = argv or ["persistent", "ephemeral"]
    errors = check(load(*dirs))
    if errors:
        print("Public-ports check FAILED:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"Public-ports check passed ({', '.join(dirs)}): only the load balancer is open to the internet.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
