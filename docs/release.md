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
- A pack name says what it was built from (`vileon-<version>+vbpl-<revision>`). A published pack never changes:
  `pack publish` refuses a name that exists. Consumers pin the name; `pack pull` checks the archive's sha256 and
  every file's checksum.
- A pack built with `--evidence` holds sentences quoted from document text and is never published (NOTICE.md).

## Releasing

1. Set `__version__` in `src/vn_legal_validity/__init__.py`, add the changelog section `## <version> (<date>)` and
   merge to `main` with green checks.
2. Tag `v<version>` on that commit and push the tag. The `release` workflow checks that the tag matches
   `__version__`, builds the wheel and sdist, checks them with `twine check` and publishes them to PyPI through
   Trusted Publishing (no stored token).
3. Packs are not released here. An adopter builds its own from the public sources (`vn-legal-validity pack build
   …`), checks it (`pack info`, `selftest`, `doctor`) and, when it runs a pack registry, publishes it there:
   `vn-legal-validity pack publish <pack> --url <registry>` with the token in `VN_LEGAL_VALIDITY_PACK_TOKEN`. The
   token is read from the environment and never printed or stored.
