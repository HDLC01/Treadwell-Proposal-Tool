"""The bell's BD role, read from BD's own users table (#970, spec #967: "BD events show only to
people with a BD role").

All team shows BD news only to someone holding an active BD login. The role is read from BD's
database the way the app reads it (BD's pool, as the bd_app-like login), so a missing grant fails
here. Anything that stops the question being answered (BD switched off, BD's database not set) is
"no BD role": BD news is never shown to someone not known to sell.
"""
import pytest

import bell
from bd import config as bd_config
from bd import db as bd_dbmod


def _user(conn, email, role="salesperson", active=True):
    conn.execute("insert into users (email, name, role, active) values (%s, %s, %s, %s)",
                 (email, "Test " + role.title(), role, active))


@pytest.fixture
def bd_on(monkeypatch):
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)


def test_an_active_bd_login_holds_the_bd_role_whatever_its_casing(bd_db, bd_on):
    _user(bd_db, "seller@example.test")

    assert bell.has_bd_role("seller@example.test") is True
    assert bell.has_bd_role("  Seller@Example.TEST ") is True


@pytest.mark.parametrize("role", ["assistant", "manager", "admin", "super_admin"])
def test_every_bd_role_counts(bd_db, bd_on, role):
    _user(bd_db, "someone@example.test", role=role)

    assert bell.has_bd_role("someone@example.test") is True


def test_a_deactivated_login_or_nobody_at_all_has_no_bd_role(bd_db, bd_on):
    _user(bd_db, "left@example.test", active=False)

    assert bell.has_bd_role("left@example.test") is False
    assert bell.has_bd_role("stranger@example.test") is False
    assert bell.has_bd_role("") is False


def test_with_bd_switched_off_nobody_has_the_bd_role(bd_db, monkeypatch):
    _user(bd_db, "seller@example.test")
    monkeypatch.setattr(bd_config, "BD_ENABLED", False)

    assert bell.has_bd_role("seller@example.test") is False


def test_a_bd_database_that_cannot_be_reached_is_no_bd_role_not_an_error(bd_db, bd_on, monkeypatch):
    _user(bd_db, "seller@example.test")

    def down():
        raise OSError("connection refused")
    monkeypatch.setattr(bd_dbmod, "connect", down)

    assert bell.has_bd_role("seller@example.test") is False
