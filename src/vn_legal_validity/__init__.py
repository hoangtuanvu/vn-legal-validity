"""vn-legal-validity: the validity layer for Vietnamese legal AI (docs/design.md)."""

from vn_legal_validity.types import (
    ARTICLE_OPS,
    ARTICLE_STALE_FLAGS,
    CAUTION_FLAGS,
    STALE_FLAGS,
    AnnotatedHit,
    ArticleChange,
    ArticleIndexProtocol,
    ArticleState,
    ArticleValidity,
    CitationCheck,
    CitationReport,
    Event,
    Flag,
    Policy,
    Resolution,
    Source,
    State,
    Successor,
    Validity,
    ValidityIndexProtocol,
)

__version__ = "0.5.0"


def __getattr__(name: str):  # the index is imported lazily so `import vn_legal_validity` stays light
    if name == "ValidityIndex":
        from vn_legal_validity.index import ValidityIndex

        return ValidityIndex
    if name == "PackError":
        from vn_legal_validity.pack import PackError

        return PackError
    raise AttributeError(name)


__all__ = ["ARTICLE_OPS", "ARTICLE_STALE_FLAGS", "CAUTION_FLAGS", "STALE_FLAGS", "AnnotatedHit", "ArticleChange",
           "ArticleIndexProtocol", "ArticleState", "ArticleValidity", "CitationCheck", "CitationReport", "Event",
           "Flag", "Policy", "Resolution", "Source", "State", "Successor", "Validity", "ValidityIndex", "PackError",
           "ValidityIndexProtocol", "__version__"]
