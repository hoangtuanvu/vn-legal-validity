#!/usr/bin/env bash
# Daily refresh: lay your status export over the base pack and, when the change looks routine, make it the pack in
# use (`current`). A service started with `--pack current --watch` reloads by itself. Guide: docs/adopter-guide.vi.md.
#
#   BASE_PACK=vileon-2.0.0+vbpl-8977887 EXPORT=/srv/exports/status.csv VN_LEGAL_VALIDITY_PACKS=/srv/packs ./refresh_daily.sh
#
# Settings (environment):
#   BASE_PACK               the base pack's name (in the packs directory) or path            (required)
#   EXPORT                  your status table: CSV, Parquet or JSON Lines, the whole table   (required)
#   VN_LEGAL_VALIDITY_PACKS   the packs directory (default ~/.cache/vn-legal-validity/packs)
#   METADATA_AS_OF          the date of rows without an as_of column (default: today)
#   KEEP                    older overlays to keep besides the active and the previous one (default 7)
#   VN_LEGAL_VALIDITY_CLI     the command to run (default: vn-legal-validity)
#
# Exit codes, for the scheduler's alert:
#   0  done (the same export again on the same day: nothing to do)
#   1  failed: a bad export (the error names the rows), a missing base pack; fix it and run again
#   2  a wrong option
#   4  built but NOT activated: the change does not look like a routine refresh. `current` is unchanged; a person
#      reviews the printed `pack diff` and runs `pack activate <new pack>` if the change is right
set -euo pipefail

: "${BASE_PACK:?set BASE_PACK to the base pack (a name in the packs directory, or a path)}"
: "${EXPORT:?set EXPORT to your status export (CSV, Parquet or JSON Lines)}"
METADATA_AS_OF="${METADATA_AS_OF:-$(date +%F)}"
KEEP="${KEEP:-7}"
CLI="${VN_LEGAL_VALIDITY_CLI:-vn-legal-validity}"

echo "refresh $(date -u +%FT%TZ): ${EXPORT} over ${BASE_PACK}"
set +e
"$CLI" pack overlay "$BASE_PACK" --metadata "$EXPORT" --metadata-as-of "$METADATA_AS_OF" --activate --keep "$KEEP"
code=$?
set -e
case "$code" in
  0) echo "refresh: done" ;;
  4) echo "refresh: NOT activated; a person decides (see the lines above)" >&2 ;;
  *) echo "refresh: failed (exit ${code})" >&2 ;;
esac
exit "$code"
