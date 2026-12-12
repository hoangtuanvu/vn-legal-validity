"""Findings met while fixing the operations side, in the pack's build code (article_events.py), since fixed; the
records are FIX-OPS-<n>. Synthetic data only."""

from __future__ import annotations

import pytest

from tests.synth_texts import write_texts
from vn_legal_validity.article_events import texts_revision
from vn_legal_validity.pack import PackError


# FIX-OPS-2 fixed: article_events.texts_revision takes a commit only (7 to 40 hexadecimal characters).
@pytest.mark.parametrize("revision", ["main", "7", "v1.0", "705ade", "g" * 40])
def test_a_texts_revision_that_pins_no_commit_is_refused(tmp_path, revision) -> None:
    """`pack upstream` (PACK-13) now reads such a revision as never up to date, so the scheduled refresh rebuilds
    the pack at a pinned commit; but a hand build still accepts it, and the pack's name and manifest then carry a
    revision that moves (a branch) or matches 1 commit in 16 ("7"). A Hugging Face commit is 40 hexadecimal
    characters; 7 of them are what the pack name keeps."""
    folder = write_texts(tmp_path / "t", folder="texts-copy")         # not a snapshot folder named by its revision
    with pytest.raises(PackError, match="hexadecimal|letters, digits"):
        texts_revision(folder, revision)


def test_a_commit_or_a_prefix_of_seven_pins_the_texts(tmp_path) -> None:
    folder = write_texts(tmp_path / "t", folder="texts-copy")
    assert texts_revision(folder, "705ade5") == "705ade5"
    assert texts_revision(folder, " " + "0123456789abcdef" * 2 + "01234567 ") == "0123456789abcdef" * 2 + "01234567"
