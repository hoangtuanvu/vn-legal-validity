"""The public contract (types.py) and the CLI dispatcher; FakeIndex must satisfy the protocol adapters rely on."""

from __future__ import annotations

from tests.fakes import FakeIndex
from vn_legal_validity import ValidityIndexProtocol, __version__
from vn_legal_validity.cli import COMMANDS, main


def test_fake_index_satisfies_the_protocol() -> None:
    assert isinstance(FakeIndex(), ValidityIndexProtocol)


def test_in_force_is_none_when_the_data_cannot_tell() -> None:
    idx = FakeIndex()
    on = "2026-12-09"
    assert idx.state("D2", on).in_force is True
    assert idx.state("D1", on).in_force is False and idx.state("D3", on).in_force is False
    assert idx.state("D5", on).in_force is None and idx.state("D6", on).in_force is None


def test_report_flags_stale_citations_and_phantom_articles() -> None:
    idx = FakeIndex()
    report = idx.check_answer("Theo Điều 35 Bộ luật Lao động 10/2012/QH13 và 45/2019/QH14 …", "2026-12-09")
    assert [c.flag for c in report.citations] == ["ended", "ok"]
    assert not report.ok and report.stale[0].suggestion == "Thay bằng Bộ luật Lao động 45/2019/QH14"
    assert idx.check_answer("Điều 999 Bộ luật Lao động 45/2019/QH14", "2026-12-09").citations[0].flag == "phantom_article"


def test_cli_lists_commands_and_refuses_unknown_ones(capsys) -> None:
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    assert all(name in out for name in COMMANDS)
    assert main(["no-such-command"]) == 2
    assert __version__.count(".") >= 2
