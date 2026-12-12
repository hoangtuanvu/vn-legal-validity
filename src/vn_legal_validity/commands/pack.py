"""vn-legal-validity pack build | overlay | activate | info | diff | gate | upstream | pull | publish | promote |
channels | verify."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from vn_legal_validity import freshness
from vn_legal_validity.commands._index import dump
from vn_legal_validity.dates import DateError
from vn_legal_validity.pack import (
    ACTIVATE_MAX_METADATA_FLIP_SHARE,
    ARTICLE_FILES_DROPPED,
    AUTO_MAX_ARTICLE_REMOVED_SHARE,
    AUTO_MAX_FLIP_SHARE,
    AUTO_MAX_NEW_CONFLICTS,
    AUTO_MAX_PARSED_LOST_SHARE,
    AUTO_MAX_REMOVED_SHARE,
    MAX_ARTICLE_REMOVED_SHARE,
    MAX_PARSED_LOST_SHARE,
    VBPL_AS_OF,
    VILEON_AS_OF,
    Overlay,
    PackError,
    activate,
    activation_gate,
    active_pack,
    article_files_dropped,
    article_summary,
    article_summary_text,
    auto_promotion_problems,
    build_overlay,
    build_pack,
    current_link,
    diff_markdown,
    diff_packs,
    find_pack,
    gate_packs,
    gate_text,
    holds_metadata,
    packs_dir,
    prune_overlays,
    read_manifest,
    read_release,
    verify,
)


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build", help="build a pack from ViLeOn's KG tables (and vbpl.vn metadata)")
    b.add_argument("--vileon", type=Path, required=True, metavar="DIR",
                   help="ViLeOn's build/kg directory (documents, changes, articles parquet)")
    b.add_argument("--vbpl", type=Path, metavar="DIR", help="data directory of th1nhng0/vietnamese-legal-documents "
                   "(metadata.parquet, relationships.parquet)")
    b.add_argument("--vbpl-revision", help="that dataset's revision (recorded; its first 7 characters name the pack)")
    b.add_argument("--vileon-version", help="ViLeOn's release (default: release.json in the KG directory, else 2.0.0)")
    b.add_argument("--vileon-as-of", help="date ViLeOn's validity is derived as of (default: release.json, else "
                   f"{VILEON_AS_OF})")
    b.add_argument("--vileon-commit", help="ViLeOn's commit, recorded for `pack upstream` (default: release.json)")
    b.add_argument("--vbpl-as-of", default=VBPL_AS_OF, help="snapshot date of the vbpl dataset")
    b.add_argument("--evidence", action="store_true",
                   help="keep ViLeOn's evidence sentences (quoted document text): local packs only, never distribute")
    b.add_argument("--out", type=Path, help="packs directory (default: $VN_LEGAL_VALIDITY_PACKS or "
                   "~/.cache/vn-legal-validity/packs)")
    b.add_argument("--name", help="pack name (default: vileon-<version>[+vbpl-<revision7>][+art-<texts revision7>]"
                                     "[+meta-<digest7>])")
    b.add_argument("--count-on", help="date of the per-state counts in the manifest (default: today)")
    b.add_argument("--metadata", type=Path, metavar="FILE", help="an adopter's own validity metadata (CSV, Parquet or "
                   "JSON Lines; docs/metadata-source.md): a third source, kept with the adopter")
    b.add_argument("--metadata-as-of", metavar="DATE", help="snapshot date of the metadata rows without an as_of")
    b.add_argument("--metadata-name", help="how the manifest names that source (default: the file name)")
    b.add_argument("--texts", type=Path, metavar="DIR", help="the texts dataset (tmquan/thuvienphapluat-vn-vbpl, its "
                   "documents-*.parquet shards): parse the amending documents into article-level change events "
                   "(numbers, operation codes, dates; never text)")
    b.add_argument("--texts-revision", metavar="REV", help="that dataset's revision (recorded; its first 7 characters "
                   "name the pack); default: the folder's name when it is a Hugging Face snapshot folder")
    o = sub.add_parser("overlay", help="lay your own validity metadata over a built pack (no ViLeOn or vbpl.vn "
                       "sources needed); with --activate, gate it and point `current` at it (docs/adopter-guide.vi.md)")
    o.add_argument("base", help="the pack to lay it over (path or name; `current` stands for the pack it lies over)")
    o.add_argument("--metadata", type=Path, required=True, metavar="FILE", help="your validity metadata: CSV, Parquet "
                   "or JSON Lines, the whole status table each time (docs/metadata-source.md)")
    o.add_argument("--metadata-as-of", metavar="DATE", help="snapshot date of the rows without an as_of (e.g. the "
                   "export's date)")
    o.add_argument("--metadata-name", help="how the manifest names that source (default: the file name)")
    o.add_argument("--name", help="pack name (default: <base>+meta-<digest of the base, the file and the options>)")
    o.add_argument("--out", type=Path, metavar="DIR", help="where to write it (default: beside the base pack)")
    o.add_argument("--count-on", help="date of the per-state counts in the manifest (default: today)")
    o.add_argument("--activate", action="store_true", help="gate it against the pack `current` points to and, when "
                   "the change looks routine, point `current` at it; otherwise exit 4 and change nothing (the first "
                   "activation checks integrity only)")
    o.add_argument("--keep", type=int, metavar="N", help="with --activate: delete this base's older overlays beyond "
                   "the N newest (never the active one, the previous one or a base pack)")
    o.add_argument("--on", help="date of the gate's state comparison (default: today)")
    o.add_argument("--max-flip-share", type=float, default=AUTO_MAX_FLIP_SHARE,
                   help="most documents that may change state, as a share of all (default %(default)s)")
    o.add_argument("--max-metadata-flip-share", type=float, default=ACTIVATE_MAX_METADATA_FLIP_SHARE,
                   help="most of the documents your data covers that may change state (default %(default)s)")
    o.add_argument("--max-new-conflicts", type=int, default=AUTO_MAX_NEW_CONFLICTS,
                   help="most new conflicts (default %(default)s)")
    o.add_argument("--max-removed-share", type=float, default=AUTO_MAX_REMOVED_SHARE,
                   help="most documents that may disappear, as a share (default %(default)s: any removal needs a person)")
    o.add_argument("--json", action="store_true", help="one JSON report on standard output")
    a = sub.add_parser("activate", help="point `current` at a pack, its checksums verified (after reviewing a refused "
                       "overlay, or to roll back)")
    a.add_argument("pack", help="path or name")
    a.add_argument("--json", action="store_true")
    df = sub.add_parser("diff", help="what a rebuilt pack changes: documents, events, state flips, conflicts")
    df.add_argument("old", help="the pack in use (path or name)")
    df.add_argument("new", help="the rebuilt pack (path or name)")
    df.add_argument("--on", help="date of the state comparison (default: today)")
    df.add_argument("--examples", type=int, default=50, help="examples per list (numbers only; default 50)")
    df.add_argument("--json", action="store_true", help="JSON instead of Markdown")
    df.add_argument("--out", type=Path, help="write to this file instead of standard output")
    df.add_argument("--id-map", type=Path, metavar="FILE", help="write old_id,new_id,method for every document (CSV)")
    df.add_argument("--changed-ids", type=Path, metavar="FILE", help="write the documents a downstream index must "
                    "refresh: new_id,old_id,change,old_state,new_state (CSV; docs/updates.md)")
    g = sub.add_parser("gate", help="may NEW replace OLD? checksums, drift, known answers and bounded change; "
                       "exit 1 with reasons")
    g.add_argument("old", help="the pack in use (path or name)")
    g.add_argument("new", help="the candidate pack (path or name)")
    g.add_argument("--on", help="date of the state comparison (default: today)")
    g.add_argument("--max-flip-share", type=float, default=0.05, help="most documents whose state may change "
                   "(default 0.05)")
    g.add_argument("--max-new-conflicts", type=int, help="most new conflicts (default: max(50, 10%% of OLD's))")
    g.add_argument("--max-removed-share", type=float, default=0.01, help="most documents that may disappear "
                   "(default 0.01)")
    g.add_argument("--max-article-removed-share", type=float, default=MAX_ARTICLE_REMOVED_SHARE,
                   help="with the article level in both packs: most of OLD's article events that may be missing from "
                   "NEW, a moved date included (default %(default)s)")
    g.add_argument("--max-parsed-lost-share", type=float, default=MAX_PARSED_LOST_SHARE,
                   help="with the article level in both packs: most of OLD's amending pairs known article by article "
                   "that NEW may no longer know (default %(default)s)")
    g.add_argument("--json", action="store_true")
    g.add_argument("--out", type=Path, help="also write the JSON report to this file")
    up = sub.add_parser("upstream", help="is upstream (ViLeOn, vbpl.vn) newer than the pack? exit 3 when an "
                        "upstream cannot be reached")
    up.add_argument("pack", nargs="?", help="path or name (default: $VN_LEGAL_VALIDITY_PACK, else the newest pack)")
    up.add_argument("--json", action="store_true")
    i = sub.add_parser("info", help="a pack's manifest summary, with its checksums verified")
    i.add_argument("pack", nargs="?", help="path or name (default: $VN_LEGAL_VALIDITY_PACK, else the newest pack)")
    i.add_argument("--json", action="store_true", help="the whole manifest as JSON")
    _add_distribution_parsers(sub)


def run(args: argparse.Namespace, name: str) -> int:
    if args.action in _DISTRIBUTION:
        return _run_distribution(args)
    if args.action == "overlay":
        return _run_overlay(args)
    if args.action == "activate":
        return _run_activate(args)
    try:
        if args.action == "upstream":
            return _run_upstream(args)
        if args.action == "gate":
            report = gate_packs(args.old, args.new, on=args.on, max_flip_share=args.max_flip_share,
                                max_new_conflicts=args.max_new_conflicts, max_removed_share=args.max_removed_share,
                                max_article_removed_share=args.max_article_removed_share,
                                max_parsed_lost_share=args.max_parsed_lost_share)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(dump(report) + "\n", encoding="utf-8")
            print(dump(report) if args.json else gate_text(report), end="\n" if args.json else "")
            return 0 if report["passed"] else 1
        if args.action == "build":
            if usage := _texts_usage(args):
                print(f"vn-legal-validity pack build: {usage}", file=sys.stderr)
                return 2
            release = read_release(args.vileon)
            out = build_pack(vileon_dir=args.vileon, vbpl_dir=args.vbpl, out_dir=args.out, name=args.name,
                             vileon_version=args.vileon_version or release.get("version") or "2.0.0",
                             vileon_as_of=args.vileon_as_of or release.get("as_of") or VILEON_AS_OF,
                             vileon_commit=args.vileon_commit or release.get("commit"),
                             vbpl_as_of=args.vbpl_as_of, vbpl_revision=args.vbpl_revision, evidence=args.evidence,
                             count_on=args.count_on, metadata=args.metadata, metadata_as_of=args.metadata_as_of,
                             metadata_name=args.metadata_name, texts_dir=args.texts,
                             texts_revision=args.texts_revision, log=lambda s: print(s, file=sys.stderr))
            print(out)
            return 0
        if args.action == "diff":
            result = diff_packs(args.old, args.new, on=args.on, examples=args.examples, id_map_path=args.id_map,
                                changed_ids_path=args.changed_ids)
            text = dump(result) + "\n" if args.json else diff_markdown(result)
            if args.out:
                args.out.write_text(text, encoding="utf-8")
            else:
                print(text, end="")
            return 0
        pack = find_pack(args.pack)
        m = read_manifest(pack, check_format=False)
        problems = verify(pack)
    except (PackError, DateError) as e:
        print(f"vn-legal-validity pack: {e}", file=sys.stderr)
        return 1
    ages, est = _freshness(pack, m)
    if args.json:
        print(dump({**m, "verified": not problems, "problems": problems, "data_age_days": ages,
                    "freshness_estimate": est}))
        return 0 if not problems else 1
    print(f"{m['name']}  ({pack})")
    print(f"  profiles: {', '.join(m['profiles'])} (default {m.get('default_profile')}); "
          f"snapshots: {', '.join(f'{k} {v}' for k, v in m['snapshots'].items())}")
    print("  data age: " + ", ".join(f"{k} {m['snapshots'][k]} ({d} days)" for k, d in ages.items()))
    if est is not None:
        print(f"  {freshness.text(est)}")
    for s in m.get("sources", []):
        print(f"  source {s['name']}: {s.get('dataset')} {s.get('version') or s.get('revision') or ''} · {s['licence']}")
        if s.get("note"):
            print(f"    {s['note']}")
    st = m.get("stats", {})
    if "crosswalk" in st:
        print(f"  crosswalk ViLeOn↔vbpl: {st['crosswalk']['total']:,}; vbpl events: {st.get('vbpl_events', 0):,}")
    print(f"  article events: {_articles_line(pack, m)}")
    for r in m.get("relationship_kinds", []):
        if r["accepted"]:
            print(f"  vbpl '{r['relationship']}' → {r['mapped_kind']} (actor {r['actor']}, "
                  f"{r['pairs_with_vileon_event']:,} pairs, direction {r['direction_share']:.0%})")
    for profile, counts in (m.get("state_counts") or {}).items():
        if profile != "on":
            print(f"  {profile} on {m['state_counts']['on']}: " + ", ".join(f"{k} {v:,}" for k, v in counts.items()))
    drift = m.get("drift")
    if drift is None:
        print("  drift: not checked (built before input contracts)")
    elif not drift["blocking"] and not drift["warnings"]:
        print("  drift: none (the inputs match the contract)")
    else:
        print(f"  drift: {len(drift['blocking'])} blocking, {len(drift['warnings'])} warning(s)")
        for line in drift["blocking"][:5]:
            print(f"    BLOCKING {line}")
        for line in drift["warnings"][:5]:
            print(f"    warning  {line}")
    print(f"  evidence included: {m.get('evidence_included')}; checksums: {'ok' if not problems else '; '.join(problems)}")
    return 0 if not problems else 1


def _articles_line(pack: Path, m: dict[str, Any]) -> str:
    """The article-level coverage of a pack (article_summary), for `pack info`."""
    try:
        s = article_summary(pack, m)
    except Exception as e:  # an unreadable file must not hide the rest of the info (`verify` names it)
        return f"unreadable ({type(e).__name__}: {e})"
    if s is not None:
        return article_summary_text(s)
    return ARTICLE_FILES_DROPPED if article_files_dropped(m) else \
        "none (built without --texts: document-level validity only)"


def _texts_usage(args: argparse.Namespace) -> str | None:
    """A usage error of --texts / --texts-revision, before anything is read (exit 2)."""
    if args.texts_revision and args.texts is None:
        return "--texts-revision needs --texts"
    if args.texts is None:
        return None
    from vn_legal_validity.article_events import texts_revision

    try:
        texts_revision(args.texts, args.texts_revision)
    except PackError as e:
        return str(e)
    return None


# ------------------------------------------------------------------------------------------ overlay / activate
def _ref(pack_dir: Path) -> str:
    """How to name a pack in a command to copy: its name when it sits in the packs directory, else its path."""
    return pack_dir.name if pack_dir.resolve().parent == packs_dir().resolve() else str(pack_dir)


def _metadata_line(stats: dict[str, Any]) -> str:
    act = stats.get("matched_act_documents", 0)      # an act stored as several documents: its row reaches them all
    return (f"{stats.get('rows_used', 0):,} rows used, {stats.get('matched', 0):,} matched to the pack's documents"
            + (f" ({act:,} more documents of the same acts)" if act else "") + ", "
            f"{stats.get('metadata_only_documents', 0):,} new documents, {stats.get('successor_events', 0):,} "
            "replacements"
            + (f"; {stats['rows_without_number']:,} rows without a number skipped" if stats.get("rows_without_number")
               else "")
            + _kept_apart(stats))


def _kept_apart(stats: dict[str, Any]) -> str:
    """Local rows that stayed new documents because of the issuer (docs/metadata-source.md, "How rows join")."""
    parts = [f"{n:,} {what}" for n, what in ((stats.get("kept_apart_issuer_differs", 0), "issuer differs"),
                                             (stats.get("kept_apart_no_issuer", 0), "issuer missing")) if n]
    return f"; kept apart: {', '.join(parts)} (local numbers join only the same issuer)" if parts else ""


def _change_line(report: dict[str, Any], against: str) -> str | None:
    d = report.get("diff")
    if not d:
        return None
    st = d["states"]
    flips = ", ".join(f"{k} {v:,}" for k, v in list(st["flips"].items())[:4])
    mine = (f"; of the documents your data covers: {st['metadata_changed']:,} of {st['metadata_documents']:,}"
            if "metadata_documents" in st else "")
    return (f"change    vs {against} on {report['on']}: {st['changed']:,} documents change state"
            + (f" ({flips})" if flips else "")
            + f"; conflicts {d['conflicts']['delta']:+,}; documents +{d['documents']['added']:,} "
            f"-{d['documents']['removed']:,}{mine}")


def _run_overlay(args: argparse.Namespace) -> int:
    """0 built (and activated, with --activate); 1 failed (a bad export, a missing base); 2 a usage error; 4 built but
    not activated: the change does not look routine, a person decides (`pack diff`, then `pack activate`)."""
    if args.keep is not None and (not args.activate or args.keep < 1):
        print("vn-legal-validity pack overlay: --keep N needs --activate and N >= 1", file=sys.stderr)
        return 2
    try:
        ov = build_overlay(args.base, args.metadata, metadata_as_of=args.metadata_as_of,
                           metadata_name=args.metadata_name, name=args.name, out_dir=args.out,
                           count_on=args.count_on, log=lambda s: print(s, file=sys.stderr))
        report: dict[str, Any] = {"pack": ov.path.name, "path": str(ov.path), "base": ov.base_name,
                                  "reused": ov.reused, "metadata": ov.stats}
        lines = [f"pack      {ov.path.name}" + ("  (built before from this base and file: kept)" if ov.reused else ""),
                 f"base      {ov.base_name}", f"your data {_metadata_line(ov.stats)}"]
        code = _activate_overlay(args, ov, report, lines) if args.activate else 0
    except (PackError, DateError) as e:
        print(f"vn-legal-validity pack overlay: {e}", file=sys.stderr)
        return 1
    print(dump(report) if args.json else "\n".join(lines))
    return code


def _activate_overlay(args: argparse.Namespace, ov: Overlay, report: dict[str, Any], lines: list[str]) -> int:
    where = ov.path.parent
    current_link(where)                          # something there that is not a link: refuse before any work
    previous = active_pack(where)
    if previous is not None and previous == ov.path.resolve():
        report["activation"] = {"activated": False, "already_active": True, "active": ov.path.name}
        lines.append(f"current   {ov.path.name} (already)")
        return 0
    enforce = previous is not None and holds_metadata(read_manifest(previous, check_format=False))
    old = previous if previous is not None else ov.base
    gate = activation_gate(old, ov.path, enforce_change=enforce, on=args.on, max_flip_share=args.max_flip_share,
                           max_new_conflicts=args.max_new_conflicts, max_removed_share=args.max_removed_share,
                           max_metadata_flip_share=args.max_metadata_flip_share)
    report["gate"] = gate
    if change := _change_line(gate, old.name):
        lines.append(change)
    if not gate["passed"]:
        report["activation"] = {"activated": False, "active": previous.name if previous else None}
        lines.append("gate      NOT ACTIVATED: the change does not look like a routine refresh; a person decides")
        lines += [f"  FAIL  {c['check']}: {c['detail']}" for c in gate["checks"]
                  if not c["passed"] and c.get("enforced", True)]
        lines += [f"current   unchanged: {previous.name if previous else '(none)'}",
                  f"review    vn-legal-validity pack diff {_ref(old)} {_ref(ov.path)}",
                  f"then      vn-legal-validity pack activate {_ref(ov.path)}    (if the change is right)"]
        return 4
    lines.append("gate      passed" + ("" if enforce else " (first activation: integrity checked; the change above "
                                                         "is shown, not limited)"))
    act = activate(ov.path, directory=where)
    pruned = (prune_overlays(where, ov.base_name, args.keep, protect=(act["active"], act["previous"]))
              if args.keep else [])
    report["activation"] = {"activated": True, **act, "pruned": pruned}
    lines.append(f"current   -> {act['active']}" + (f"  (was {act['previous']})" if act["previous"] else ""))
    if act["previous"]:
        lines.append(f"rollback  vn-legal-validity pack activate {act['previous']}")
    if pruned:
        lines.append(f"removed   {len(pruned)} older overlay(s): {', '.join(pruned)}")
    return 0


def _run_activate(args: argparse.Namespace) -> int:
    try:
        act = activate(args.pack)
    except PackError as e:
        print(f"vn-legal-validity pack activate: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(dump(act))
    elif act["previous"] == act["active"]:
        print(f"current   {act['active']} (already)")
    else:
        print(f"current   -> {act['active']}" + (f"  (was {act['previous']})" if act["previous"] else ""))
        if act["previous"]:
            print(f"rollback  vn-legal-validity pack activate {act['previous']}")
    return 0


def _freshness(pack: Path, m: dict[str, Any]) -> tuple[dict[str, int], dict[str, Any] | None]:
    """Days since each source's snapshot, and the estimate of documents ended since then (freshness.py)."""
    import datetime as dt

    from vn_legal_validity.dates import today

    now = today()
    ages = {k: (dt.date.fromisoformat(now) - dt.date.fromisoformat(v)).days for k, v in (m.get("snapshots") or {}).items()}
    try:
        est = freshness.estimate(freshness.from_pack(pack, m), now)
    except (PackError, OSError, ValueError, KeyError):   # a broken pack still gets its info printed
        est = None
    return ages, est


def _run_upstream(args: argparse.Namespace) -> int:
    from vn_legal_validity import upstream

    report = upstream.check(read_manifest(find_pack(args.pack), check_format=False))
    print(dump(report) if args.json else upstream.text(report), end="\n" if args.json else "")
    return 3 if report["unreachable"] else 0


# ------------------------------------------------------------------------------------- pull / publish / verify
_DISTRIBUTION = ("pull", "publish", "archive", "verify", "promote", "channels")


def _add_distribution_parsers(sub: Any) -> None:
    from vn_legal_validity._site import DEFAULT_PACK_URL_NAME

    base_help = f"registry base URL (default: $VN_LEGAL_VALIDITY_PACK_URL, else {DEFAULT_PACK_URL_NAME})"
    p = sub.add_parser("pull", help="download a published pack (by name, or the one a channel points to), verify "
                       "it and install it")
    p.add_argument("name", nargs="?", help="pack name, e.g. vileon-2.0.0+vbpl-8977887 (or --channel)")
    p.add_argument("--channel", help="the pack this channel points to now (latest, stable)")
    p.add_argument("--url", help=base_help)
    p.add_argument("--packs-dir", type=Path, help="install into this folder (default: $VN_LEGAL_VALIDITY_PACKS or "
                   "~/.cache/vn-legal-validity/packs)")
    p.add_argument("--force", action="store_true", help="replace an installed copy that differs")
    u = sub.add_parser("publish", help="upload a verified pack (token: $VN_LEGAL_VALIDITY_GITLAB_TOKEN or "
                       "$CI_JOB_TOKEN; packs are immutable)")
    u.add_argument("pack", help="path or name of the pack")
    u.add_argument("--url", help=base_help)
    u.add_argument("--channel", help="also point this channel at the pack (latest; promote to stable after review)")
    u.add_argument("--gate-report", type=Path, metavar="FILE", help="the `pack gate --out` report: recorded in the "
                   "channel index; a failed gate is refused")
    a = sub.add_parser("archive", help="write the files `publish` uploads (archive, sha256, manifest) to a folder, "
                       "for a static host or an offline copy; `pull --url` installs from there (file:// for a folder)")
    a.add_argument("pack", help="path or name of the pack")
    a.add_argument("--out", type=Path, default=Path("dist-packs"), help="folder that gets <pack name>/ "
                   "(default: %(default)s)")
    pr = sub.add_parser("promote", help="point a channel at a published pack (a person's step, e.g. latest -> stable)")
    pr.add_argument("name", nargs="?", help="pack name (or --from-channel)")
    pr.add_argument("--channel", required=True, help="the channel to move, e.g. stable")
    pr.add_argument("--from-channel", help="promote the pack this channel points to, e.g. latest")
    pr.add_argument("--url", help=base_help)
    pr.add_argument("--auto", action="store_true", help="promote only when --gate-report passed for this pack and "
                    "its change stays within the auto thresholds; otherwise exit 4 (needs a person), changing nothing")
    pr.add_argument("--gate-report", type=Path, metavar="FILE", help="the `pack gate --out` report (with --auto)")
    pr.add_argument("--max-flip-share", type=float, default=AUTO_MAX_FLIP_SHARE,
                    help="most documents that may change state, as a share (default %(default)s: weeks of normal change)")
    pr.add_argument("--max-new-conflicts", type=int, default=AUTO_MAX_NEW_CONFLICTS,
                    help="most new conflicts (default %(default)s)")
    pr.add_argument("--max-removed-share", type=float, default=AUTO_MAX_REMOVED_SHARE,
                    help="most removed documents, as a share (default %(default)s: any removal needs a person)")
    pr.add_argument("--max-article-removed-share", type=float, default=AUTO_MAX_ARTICLE_REMOVED_SHARE,
                    help="most of the article events that may be missing from the new pack, a moved date included "
                    "(default %(default)s)")
    pr.add_argument("--max-parsed-lost-share", type=float, default=AUTO_MAX_PARSED_LOST_SHARE,
                    help="most of the amending pairs known article by article that the new pack may no longer know "
                    "(default %(default)s)")
    pr.add_argument("--allow-drift-warnings", action="store_true",
                    help="promote even when the new pack's inputs had drift warnings (never with blocking drift)")
    ch = sub.add_parser("channels", help="the registry's channels and published packs")
    ch.add_argument("--url", help=base_help)
    ch.add_argument("--json", action="store_true")
    v = sub.add_parser("verify", help="check every file of a pack against its manifest")
    v.add_argument("pack", nargs="?", help="path or name (default: $VN_LEGAL_VALIDITY_PACK, else the newest pack)")
    v.add_argument("--json", action="store_true")


def _auto_promotion_refused(args: argparse.Namespace, D: Any) -> int:
    """0 when ``promote --auto`` may go ahead; 2 for a usage error, 1 for an unreadable report, 4 when a person must
    decide (the reasons go to stderr)."""
    import json

    if not args.gate_report:
        print("vn-legal-validity pack promote: --auto needs --gate-report", file=sys.stderr)
        return 2
    try:
        gate = json.loads(args.gate_report.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"vn-legal-validity pack promote: --gate-report: {e}", file=sys.stderr)
        return 1
    name = args.name or (D.read_index(args.url)["channels"].get(args.from_channel) if args.from_channel else None)
    problems = auto_promotion_problems(gate, name=name or "", max_flip_share=args.max_flip_share,
                                       max_new_conflicts=args.max_new_conflicts,
                                       max_removed_share=args.max_removed_share,
                                       allow_drift_warnings=args.allow_drift_warnings,
                                       max_article_removed_share=args.max_article_removed_share,
                                       max_parsed_lost_share=args.max_parsed_lost_share)
    if problems:
        print("vn-legal-validity pack promote: needs a person: " + "; ".join(problems), file=sys.stderr)
        return 4
    return 0


def _run_distribution(args: argparse.Namespace) -> int:
    from vn_legal_validity import distribution as D

    try:
        if args.action == "pull":
            if bool(args.name) == bool(args.channel):
                print("vn-legal-validity pack pull: give a pack name or --channel (not both)", file=sys.stderr)
                return 2
            if args.channel:
                print(D.pull_channel(args.channel, base=args.url, packs_dir=args.packs_dir, force=args.force))
            else:
                print(D.pull(args.name, base=args.url, packs_dir=args.packs_dir, force=args.force))
            return 0
        if args.action == "promote":
            if args.auto and (code := _auto_promotion_refused(args, D)):
                return code
            r = D.promote(args.name, args.channel, base=args.url, from_channel=args.from_channel,
                          by="auto-promote" if args.auto else "promote")
            print(f"{r['channel']}: {r['previous'] or '(none)'} -> {r['name']}"
                  + (" (auto: the gate passed and the change is within the thresholds)" if args.auto else ""))
            return 0
        if args.action == "channels":
            idx = D.read_index(args.url)
            if args.json:
                print(dump(idx))
                return 0
            for ch_name, pack_name in sorted(idx["channels"].items()):
                print(f"{ch_name}: {pack_name}")
            for e in sorted(idx["packs"], key=lambda e: e.get("published_at") or "", reverse=True):
                gate = e.get("gate") or {}
                print(f"  {e['name']}  published {e.get('published_at')}  gate "
                      f"{'passed' if gate.get('passed') else 'failed' if gate else '-'}  "
                      f"channels {', '.join(e.get('channels') or []) or '-'}")
            return 0
        pack = find_pack(args.pack)
        if args.action == "archive":
            for f in D.write_release(pack, args.out):
                print(f)
            return 0
        if args.action == "publish":
            gate = None
            if args.gate_report:
                import json

                try:
                    gate = json.loads(args.gate_report.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as e:
                    print(f"vn-legal-validity pack publish: --gate-report: {e}", file=sys.stderr)
                    return 1
            for url in D.publish(pack, base=args.url, channel=args.channel, gate=gate):
                print(url)
            return 0
        problems = verify(pack)
    except PackError as e:
        print(f"vn-legal-validity pack {args.action}: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(dump({"pack": str(pack), "verified": not problems, "problems": problems}))
    else:
        print(f"{pack}: " + ("every file matches the manifest" if not problems else "; ".join(problems)))
    return 0 if not problems else 1
