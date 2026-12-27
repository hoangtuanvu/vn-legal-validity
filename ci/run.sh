#!/usr/bin/env bash
# Every CI job is a thin call to this script, so a laptop and a runner do the same thing:
#
#   ci/run.sh lint        ruff
#   ci/run.sh typecheck   mypy on src/ (pyproject.toml lists the modules not type-clean yet)
#   ci/run.sh test        the test suite with coverage (floor in pyproject.toml); junit and cobertura in artifacts/
#   ci/run.sh build       wheel and sdist in dist/, checked; with $RELEASE_TAG the tag must be v<version>
#   ci/run.sh audit       known vulnerabilities in the locked dependencies (pip-audit)
#   ci/run.sh helm        helm lint and template of deploy/helm/vn-legal-validity
#   ci/run.sh secrets     no key-shaped string in a tracked file
#   ci/run.sh refresh     scheduled data refresh (docs/updates.md): upstream newer than the `stable` pack? Then fetch
#                         the inputs (the texts too when stable has the article level), build, diff, gate against
#                         stable and publish to `latest`; with AUTO_PROMOTE=1 also promote to `stable` when the change
#                         is normal (exit 4 if not)
#   ci/run.sh promote     move `stable` to the pack `latest` names (the manual promote-stable job: a person's step)
#
# Tests use synthetic data only: the ones that need the real pack skip without it.
set -euo pipefail
cd "$(dirname "$0")/.."
target="${1:?usage: ci/run.sh lint|typecheck|test|build|audit|helm|secrets|refresh|promote}"
case "$target" in
  lint)
    uv run --frozen --only-group dev ruff check .
    ;;
  typecheck)
    uv sync --frozen
    uv run --frozen mypy src/vn_legal_validity
    ;;
  test)
    uv sync --frozen
    mkdir -p artifacts
    env -u VN_LEGAL_VALIDITY_PACK uv run --frozen pytest -o addopts="" -q --cov --cov-report=term \
      --cov-report=xml:artifacts/coverage.xml --junitxml=artifacts/junit.xml
    ;;
  build)
    python3 ci/check_release.py version "${RELEASE_TAG:-}"
    rm -rf dist
    uv build --out-dir dist
    python3 ci/check_release.py dist dist
    ;;
  audit)
    mkdir -p artifacts
    uv export --frozen --all-groups --no-emit-project --format requirements-txt -o artifacts/requirements.txt >/dev/null
    # orjson <= 3.13.0 (PYSEC-2026-4403..4406, published 2026-12-08..10): no fixed release yet. orjson comes only through
    # the optional langchain extra (langgraph-sdk, langsmith); this package never calls it. Skipped on the owner's
    # decision (2026-12-12); drop these four when orjson ships a fix and the lock takes it (CHANGELOG 0.4.0, Security).
    # pillow <= 13.0.0 (CVE-2026-137940, published 2026-12-22): no fixed release yet. Pillow comes only through the
    # notebooks group (matplotlib, for notebook 03's charts); this package never imports it. Skipped on the owner's
    # decision (2026-12-27); drop it when Pillow ships a fix and the lock takes it (CHANGELOG 0.5.0, Security).
    uvx --from 'pip-audit>=2.7' pip-audit --requirement artifacts/requirements.txt --disable-pip --progress-spinner off \
      --ignore-vuln PYSEC-2026-4403 --ignore-vuln PYSEC-2026-4404 --ignore-vuln PYSEC-2026-4405 \
      --ignore-vuln PYSEC-2026-4406 --ignore-vuln CVE-2026-137940
    ;;
  helm)
    helm lint deploy/helm/vn-legal-validity
    helm template vn-legal-validity deploy/helm/vn-legal-validity >/dev/null
    echo "helm template: ok"
    ;;
  secrets)
    python3 ci/secret_scan.py
    ;;
  refresh)
    uv sync --frozen
    rm -rf work && mkdir -p artifacts work/packs
    if ! uv run --frozen vn-legal-validity pack pull --channel stable --packs-dir work/packs > artifacts/stable.txt; then
      echo "refresh: no stable pack on the registry yet: publish and promote the first one by hand (docs/updates.md)" >&2
      exit 1
    fi
    stable="$(tail -n 1 artifacts/stable.txt)"
    set +e
    uv run --frozen vn-legal-validity pack upstream "$stable" --json > artifacts/upstream.json
    rc=$?
    set -e
    if [ "$rc" -ne 0 ]; then
      echo "refresh: an upstream could not be reached; see artifacts/upstream.json" >&2
      exit 1
    fi
    if [ "$(python3 -c 'import json; print(json.load(open("artifacts/upstream.json"))["rebuild_due"])')" != "True" ]; then
      echo "refresh: the stable pack is up to date with upstream"
      exit 0
    fi
    # a stable pack built with the texts (Layer 2): the texts are fetched too, at the revision `pack upstream` pinned,
    # each shard checked against its sha256 ($TEXTS_CACHE_DIR keeps them between runs), and the rebuild keeps the
    # article level, so the gate compares like with like
    python3 ci/fetch_inputs.py --upstream artifacts/upstream.json --out work/inputs
    # shellcheck disable=SC1091  # written by ci/fetch_inputs.py from validated values only
    . work/inputs/build.env
    uv run --frozen vn-legal-validity pack build --vileon work/inputs/kg --vbpl work/inputs/vbpl \
      --vbpl-revision "$VBPL_REVISION" --vbpl-as-of "$VBPL_AS_OF" \
      ${TEXTS_REVISION:+--texts "work/inputs/texts/$TEXTS_REVISION" --texts-revision "$TEXTS_REVISION"} \
      --out work/packs > artifacts/built.txt
    new="$(tail -n 1 artifacts/built.txt)"
    uv run --frozen vn-legal-validity pack diff "$stable" "$new" --out artifacts/diff.md \
      --id-map artifacts/id-map.csv --changed-ids artifacts/changed-ids.csv
    if ! uv run --frozen vn-legal-validity pack gate "$stable" "$new" --out artifacts/gate.json; then
      echo "refresh: the gate failed: a person reviews artifacts/gate.json and artifacts/diff.md (docs/updates.md)" >&2
      exit 1
    fi
    uv run --frozen vn-legal-validity pack publish "$new" --channel latest --gate-report artifacts/gate.json
    if [ "${AUTO_PROMOTE:-0}" = "1" ]; then
      # stable without a person only for a normal change (docs/updates.md); exit 4 = "needs a person": the manual
      # promote-stable job stays, and the job is allowed to fail with that code only
      auto=(--max-flip-share "${AUTO_MAX_FLIP_SHARE:-0.005}" --max-new-conflicts "${AUTO_MAX_NEW_CONFLICTS:-20}"
            --max-removed-share "${AUTO_MAX_REMOVED_SHARE:-0}"
            --max-article-removed-share "${AUTO_MAX_ARTICLE_REMOVED_SHARE:-0.005}"
            --max-parsed-lost-share "${AUTO_MAX_PARSED_LOST_SHARE:-0.005}")
      if [ "${AUTO_ALLOW_DRIFT_WARNINGS:-0}" = "1" ]; then auto+=(--allow-drift-warnings); fi
      set +e
      uv run --frozen vn-legal-validity pack promote "$(basename "$new")" --channel stable --auto \
        --gate-report artifacts/gate.json "${auto[@]}"
      rc=$?
      set -e
      if [ "$rc" -eq 4 ]; then
        echo "refresh: published to latest; stable needs a person: run the promote-stable job (docs/updates.md)" >&2
        exit 4
      fi
      [ "$rc" -eq 0 ] || exit "$rc"
    fi
    ;;
  promote)
    uv sync --frozen
    uv run --frozen vn-legal-validity pack promote --channel stable --from-channel latest
    ;;
  *)
    echo "ci/run.sh: unknown target '$target'" >&2
    exit 2
    ;;
esac
