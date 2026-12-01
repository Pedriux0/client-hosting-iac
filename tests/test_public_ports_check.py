from pathlib import Path

from public_ports_check import check
from tfparse import load

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_good_fixture_passes():
    assert check(load(FIXTURES / "ports_good")) == []


def test_non_load_balancer_group_open_to_internet_fails():
    errors = check(load(FIXTURES / "ports_bad_sg"))
    assert len(errors) == 1
    assert "web_ssh" in errors[0] and "not a load balancer security group" in errors[0]


def test_public_database_fails():
    errors = check(load(FIXTURES / "ports_bad_rds"))
    assert errors == ["aws_db_instance.main: publicly_accessible = true"]


def test_port_80_without_redirect_fails():
    errors = check(load(FIXTURES / "ports_bad_listener"))
    assert len(errors) == 1
    assert "port 80" in errors[0]


def test_this_repository_passes():
    assert check(load(ROOT / "persistent", ROOT / "ephemeral")) == []
