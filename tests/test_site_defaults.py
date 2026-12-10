"""A build without a default pack registry (the public one) asks for --url instead of guessing a place."""

from __future__ import annotations

import pytest

from vn_legal_validity import distribution as D


def test_a_build_without_a_default_registry_asks_for_one(monkeypatch) -> None:
    monkeypatch.setattr(D, "DEFAULT_BASE", "")
    monkeypatch.delenv(D.BASE_ENV, raising=False)
    with pytest.raises(D.DistributionError, match=r"--url"):
        D.default_base()
    monkeypatch.setenv(D.BASE_ENV, "http://127.0.0.1:9/registry")
    assert D.default_base() == "http://127.0.0.1:9/registry"


def test_the_site_module_names_its_default() -> None:
    from vn_legal_validity import _site

    assert isinstance(_site.DEFAULT_PACK_URL, str) and _site.DEFAULT_PACK_URL_NAME


def test_following_a_channel_without_a_registry_stops_at_start(monkeypatch) -> None:
    """Not an error logged every --check-every: the service refuses to start, naming the flag and the variable."""
    from vn_legal_validity import service as S

    monkeypatch.setattr(D, "DEFAULT_BASE", "")
    monkeypatch.delenv(D.BASE_ENV, raising=False)
    args = type("Args", (), {"follow_channel": "stable", "check_every": "1h", "registry_url": None})()
    with pytest.raises(S.ConfigError, match=r"--registry-url.*" + D.BASE_ENV):
        S.start_follower(None, args)


def test_a_bad_follow_option_is_named_before_a_missing_registry(monkeypatch) -> None:
    """The options are checked first: the same error in every build, whatever its default registry."""
    from vn_legal_validity import service as S

    monkeypatch.setattr(D, "DEFAULT_BASE", "")
    monkeypatch.delenv(D.BASE_ENV, raising=False)
    args = type("Args", (), {"follow_channel": "stable", "check_every": "5s", "registry_url": None})()
    with pytest.raises(S.ConfigError, match="at least 60 seconds"):
        S.start_follower(None, args)


@pytest.mark.parametrize("argv", [["serve", "--help"], ["pack", "pull", "--help"]])
def test_registry_help_names_this_builds_default(monkeypatch, capsys, argv) -> None:
    """The help says where the registry commands go in this build (_site.py), never a hard-coded place."""
    from vn_legal_validity import _site
    from vn_legal_validity.cli import main

    monkeypatch.setattr(_site, "DEFAULT_PACK_URL_NAME", "SITEREGISTRYNAME")
    with pytest.raises(SystemExit):
        main(argv)
    out = capsys.readouterr().out
    assert "SITEREGISTRYNAME" in out and "GitLab generic packages" not in out
