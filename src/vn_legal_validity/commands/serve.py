"""`vn-legal-validity serve`: the REST service (extra: server).

In production: bearer tokens from VN_LEGAL_VALIDITY_API_TOKENS(_FILE), VN_LEGAL_VALIDITY_ADMIN_TOKEN for POST /admin/reload,
the pack verified (checksums) before the service starts, SIGHUP reloading it, JSON logs on stdout, and a graceful
shutdown on SIGTERM (docs/recipes/rest.md).
"""

from __future__ import annotations

import argparse
import json
import os

from vn_legal_validity.commands._index import PACK_ENV, add_pack_arguments, fail, load_or_report
from vn_legal_validity.service import add_service_arguments


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    add_pack_arguments(parser)
    parser.add_argument("--host", default="127.0.0.1", help="bind address (0.0.0.0 in a container)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-docs", action="store_true", help="serve no /docs, /redoc or /openapi.json")
    parser.add_argument("--print-openapi", action="store_true",
                        help="print the OpenAPI document and exit (no pack needed)")
    add_service_arguments(parser)


def run(args: argparse.Namespace, name: str) -> int:
    try:
        import uvicorn

        from vn_legal_validity.adapters.server import create_app
    except ImportError as e:
        return fail(name, f"needs the optional extra: pip install 'vn-legal-validity[server]' ({e.name} is missing)")
    from vn_legal_validity.pack import PackError
    from vn_legal_validity.service import (
        Auth,
        ConfigError,
        IndexHolder,
        Metrics,
        configure_logging,
        holder_for,
        install_reload_signal,
        start_follower,
        uvicorn_options,
        warn_if_open,
    )

    if args.print_openapi:
        print(json.dumps(create_app(IndexHolder(None)).openapi(), ensure_ascii=False, indent=2))
        return 0
    try:
        auth = Auth.from_env()
    except ConfigError as e:
        return fail(name, str(e))
    index = load_or_report(args, name, explicit=True)
    if index is None:
        return 2
    try:
        holder = holder_for(index, args.pack or os.environ.get(PACK_ENV), args.profile)
    except PackError as e:
        return fail(name, f"the pack failed verification: {e}")
    configure_logging(args.log_level, args.log_format)
    warn_if_open(auth, "rest")
    install_reload_signal(holder)
    try:
        start_follower(holder, args)
    except ConfigError as e:
        return fail(name, str(e))
    app = create_app(holder, auth=auth, metrics=Metrics("rest"), docs=not args.no_docs,
                     max_body_bytes=args.max_body_bytes)
    uvicorn.run(app, host=args.host, port=args.port, **uvicorn_options(args))
    return 0
