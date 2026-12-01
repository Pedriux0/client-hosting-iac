"""Read Terraform (.tf) files into plain Python data, without running Terraform.

Used by the CI checks in this folder. They need no AWS credentials and no
Terraform state: they only read the code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import hcl2

VAR_REF = re.compile(r"^\$\{var\.([A-Za-z0-9_-]+)\}$")
RESOURCE_REF = re.compile(r"\$\{([a-z0-9_]+)\.([A-Za-z0-9_-]+)(?:\[[^\]]*\])?\.[a-z_*\[\]]+\}")


def clean(value):
    """Strip the quotes python-hcl2 keeps around string literals, recursively."""
    if isinstance(value, str):
        if len(value) >= 2 and value[0] == value[-1] == '"':
            return value[1:-1]
        return value
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items() if not k.startswith("__")}
    return value


@dataclass
class Resource:
    type: str
    name: str
    attrs: dict
    file: str

    @property
    def address(self) -> str:
        return f"{self.type}.{self.name}"


@dataclass
class Module:
    resources: list[Resource] = field(default_factory=list)
    variables: dict[str, object] = field(default_factory=dict)
    locals: dict[str, object] = field(default_factory=dict)

    def of_type(self, *types: str) -> list[Resource]:
        return [r for r in self.resources if r.type in types]

    def resolve(self, value):
        """Replace a bare "${var.x}" with that variable's default, if it has one."""
        if isinstance(value, str):
            m = VAR_REF.match(value)
            if m and m.group(1) in self.variables:
                return self.variables[m.group(1)]
        return value


def load(*dirs: str | Path) -> Module:
    """Load every .tf file directly inside the given directories."""
    module = Module()
    for d in dirs:
        for path in sorted(Path(d).glob("*.tf")):
            with path.open() as fh:
                data = hcl2.load(fh)
            for block in data.get("resource", []):
                for rtype, named in block.items():
                    for rname, attrs in named.items():
                        module.resources.append(Resource(clean(rtype), clean(rname), clean(attrs), str(path)))
            for block in data.get("locals", []):
                module.locals.update(clean(block))
            for block in data.get("variable", []):
                for vname, attrs in block.items():
                    attrs = clean(attrs)
                    if "default" in attrs:
                        module.variables[clean(vname)] = attrs["default"]
    return module


LENGTH_OF_LOCAL = re.compile(r"^\$\{length\(local\.([A-Za-z0-9_-]+)\)\}$")


def count_of(module: Module, resource: Resource) -> int | None:
    """How many copies a resource's `count` creates; None if it can't be worked out."""
    value = resource.attrs.get("count")
    if value is None:
        return 1
    if isinstance(value, int):
        return value
    m = LENGTH_OF_LOCAL.match(str(value))
    if m and isinstance(module.locals.get(m.group(1)), list):
        return len(module.locals[m.group(1)])
    return None


def referenced(value) -> set[str]:
    """Resource addresses (type.name) referenced inside a value."""
    found: set[str] = set()
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, str):
            for m in RESOURCE_REF.finditer(item):
                found.add(f"{m.group(1)}.{m.group(2)}")
    return found


def blocks(value) -> list[dict]:
    """A nested block is parsed as a list of dicts; normalise single dicts too."""
    if isinstance(value, dict):
        return [value]
    return [v for v in value or [] if isinstance(v, dict)]
