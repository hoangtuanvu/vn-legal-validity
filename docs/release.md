# Versions and releases

## Versioning

- The package follows semantic versioning. While the major version is 0, a minor release (0.x) may add features;
  a patch release (0.x.y) only fixes.
- **The contract** is `src/vn_legal_validity/types.py` (v1): the types, states, flags and the
  `ValidityIndexProtocol` adapters rely on. Within 0.x it changes only additively (new optional fields at the
  end, new flags outside `STALE_FLAGS` unless a release note says otherwise, new methods). Removing or renaming
  anything is announced one minor release ahead in the changelog and keeps a deprecated alias for that release.
- **CLI and REST**: subcommands, options and endpoints follow the same rule; response fields are only added.

## Pack formats

- Every pack's `manifest.json` carries `format_version`. A build writes `FORMAT_VERSION` and reads the versions in
  `SUPPORTED_FORMAT_VERSIONS` (`src/vn_legal_validity/pack.py`). Loading any other format fails with a message
  naming the supported versions.
- The format version goes up on any change a reader of the previous version would misread: a column removed,
  renamed or re-typed, a file added that readers must use, a changed meaning. Adding a column readers may ignore
  does not change it.
- A pack name says what it was built from: `vileon-<version>+vbpl-<revision>`, then `+art-<texts revision>` with the
  article-level files (`pack build --texts`) and `+meta-<digest>` for an adopter's overlay (each revision or digest
  cut to 7 characters). A published pack never changes: `pack publish` refuses a name that exists. Consumers pin the
  name; `pack pull` checks the archive's sha256 and every file's checksum.
- A pack built with `--evidence` holds sentences quoted from document text and is never published (NOTICE.md).
- A pack built with `--texts` holds only numbers, codes, dates and ids derived from the amending documents' texts
  (NOTICE.md); `vileon-2.0.0+vbpl-8977887+art-705ade5` is published. Its `format_version` stays 1, so
  0.3.2 reads it and ignores the article-level files and the document links.
- The publish guard (`pack publish`, `pack archive`) refuses what is not metadata: a manifest listing a file that is not
  a pack file (or leaving a base file out), one article-level file without the other, a base file column outside the
  pack's contract, any value in `events.evidence` or `articles.heading` whatever `evidence_included` says (so a
  0.2.0-built pack, which kept headings, is never published), parquet footer keys other than `ARROW:schema` or
  metadata in the Arrow schema, an article-level value of another form than an id, a number, a code or a date, and
  text in the manifest's `stats.articles`; a file it cannot read is named as a problem, never a traceback. The
  optional columns of `article_events.parquet` travel (`attached`, `narrowed` and `evidence_only`, Boolean;
  `uncertain_from`, a date or empty), and so does a pack without them. The document links
  (`document_links.parquet`) travel when they hold pack document ids and the relationship's name only. `pack gate`
  runs the same checks on the files a pack lists (`article files`, `document links`), so a pack the guard refuses
  never passes the gate or activates as an overlay. `pack pull` stays lenient on purpose about extra optional files
  (an older reader installs a newer pack), but strict about the archive: it refuses a member the published manifest
  does not name, an archive that unpacks to more than the download bound (both before writing it), and a manifest
  without its file list.
- Tokens go only to their URL's origin: a registry or KG token is dropped on any redirect to another scheme, host or
  port, and on any redirect to plain http, even on the same host.

## Releasing

1. Set `__version__` in `src/vn_legal_validity/__init__.py` and the chart's `version` and `appVersion` in
   `deploy/helm/vn-legal-validity/Chart.yaml`, add the changelog section `## <version> (<date>)` and merge to `main`
   with green checks.
2. Tag `v<version>` on that commit and push the tag. The `release` workflow checks that the tag matches
   `__version__`, builds the wheel and sdist, checks them with `twine check` and publishes them to PyPI through
   Trusted Publishing (no stored token).
3. A data pack is released apart from the code, as a GitHub Release tagged with the pack's name (for example
   `vileon-2.0.0+vbpl-8977887`; the `release` workflow runs for `v<digit>` tags only). Build it from the public
   sources with the released version (`vn-legal-validity pack build …`), check it (`pack info`, `selftest`,
   `doctor`, and `pack gate` against the pack it follows), write its release files with `vn-legal-validity pack
   archive <pack> --out dist-packs` and attach the three files of `dist-packs/<name>/` to the release
   (`gh release create <name> dist-packs/<name>/* --latest=false`). `vn-legal-validity pack pull <name> --url
   https://github.com/hoangtuanvu/vn-legal-validity/releases/download` then installs it. A released pack never changes: a
   new build gets a new name.
4. An adopter that runs its own pack registry publishes there: `vn-legal-validity pack publish <pack> --url
   <registry>` with the token in `VN_LEGAL_VALIDITY_PACK_TOKEN`. The token is read from the environment and never
   printed or stored.
