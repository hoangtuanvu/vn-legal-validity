"""vn-legal-validity pack build | info | diff | gate | upstream | pull | publish | promote | channels | verify."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from vn_legal_validity import freshness
from vn_legal_validity.commands._index import dump
from vn_legal_validity.dates import DateError
from vn_legal_validity.pack import (
    AUTO_MAX_FLIP_SHARE,
    AUTO_MAX_NEW_CONFLICTS,
    AUTO_MAX_REMOVED_SHARE,
    VBPL_AS_OF,
    VILEON_AS_OF,
    PackError,
    auto_promotion_problems,
    build_pack,
    diff_markdown,
    diff_packs,
    find_pack,
    gate_packs,
    gate_text,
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
    b.add_argument("--name", help="pack name (default: vileon-<version>[+vbpl-<revision>])")
    b.add_argument("--count-on", help="date of the per-state counts in the manifest (default: today)")
    b.add_argument("--metadata", type=Path, metavar="FILE", help="an adopter's own validity metadata (CSV, Parquet or "
                   "JSON Lines; docs/metadata-source.md): a third source, kept with the adopter")
    b.add_argument("--metadata-as-of", metavar="DATE", help="snapshot date of the metadata rows without an as_of")
    b.add_argument("--metadata-name", help="how the manifest names that source (default: the file name)")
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
    try:
        if args.action == "upstream":
            return _run_upstream(args)
        if args.action == "gate":
            report = gate_packs(args.old, args.new, on=args.on, max_flip_share=args.max_flip_share,
                                max_new_conflicts=args.max_new_conflicts, max_removed_share=args.max_removed_share)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(dump(report) + "\n", encoding="utf-8")
            print(dump(report) if args.json else gate_text(report), end="\n" if args.json else "")
            return 0 if report["passed"] else 1
        if args.action == "build":
            release = read_release(args.vileon)
            out = build_pack(vileon_dir=args.vileon, vbpl_dir=args.vbpl, out_dir=args.out, name=args.name,
                             vileon_version=args.vileon_version or release.get("version") or "2.0.0",
                             vileon_as_of=args.vileon_as_of or release.get("as_of") or VILEON_AS_OF,
                             vileon_commit=args.vileon_commit or release.get("commit"),
                             vbpl_as_of=args.vbpl_as_of, vbpl_revision=args.vbpl_revision, evidence=args.evidence,
                             count_on=args.count_on, metadata=args.metadata, metadata_as_of=args.metadata_as_of,
                             metadata_name=args.metadata_name, log=lambda s: print(s, file=sys.stderr))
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
    st = m.get("stats", {})
    if "crosswalk" in st:
        print(f"  crosswalk ViLeOn↔vbpl: {st['crosswalk']['total']:,}; vbpl events: {st.get('vbpl_events', 0):,}")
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
_DISTRIBUTION = ("pull", "publish", "verify", "promote", "channels")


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
                                       allow_drift_warnings=args.allow_drift_warnings)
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
