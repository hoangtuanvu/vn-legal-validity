"""The docs review: the pack build's `--texts-revision` against what the docs say it takes.

docs/design.md §11.1: "`--texts-revision` is a commit (7 to 40 hexadecimal characters; a branch or tag name is refused)
and defaults to a snapshot folder's 40-hex name, with which it must agree"; CHANGELOG 0.4.0: "takes a commit only (7 to
40 hexadecimal characters)". Invented revisions in a temporary folder only.
"""

from __future__ import annotations

import pytest

from vn_legal_validity import article_events as AE
from vn_legal_validity.pack import PackError

COMMIT = "0123456789abcdef0123456789abcdef01234567"      # an invented 40-hex revision


def test_a_short_commit_that_names_the_snapshot_folders_revision_is_accepted(tmp_path) -> None:
    snapshot = tmp_path / COMMIT
    snapshot.mkdir()
    assert AE.texts_revision(snapshot, None) == COMMIT                 # the folder's name, as documented
    with pytest.raises(PackError):
        AE.texts_revision(snapshot, "fedcba9")                          # another commit: refused, as documented
    rev = AE.texts_revision(snapshot, COMMIT[:7])                       # the same commit, written short
    assert COMMIT.startswith(rev.lower())
