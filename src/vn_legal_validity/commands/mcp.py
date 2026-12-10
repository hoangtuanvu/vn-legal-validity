"""`vn-legal-validity mcp`: the MCP server over stdio or streamable HTTP (extra: mcp).

Over HTTP, the REST service's operations: bearer tokens from VN_LEGAL_VALIDITY_API_TOKENS(_FILE) on the MCP endpoint,
/livez, /readyz, /healthz and /metrics open, JSON logs on stdout, SIGHUP reloading the pack, graceful shutdown. Over
stdio (one local client, the stdout is the protocol) there is no auth and no log on stdout.
"""

from __future__ import annotations

import argparse
import os

from vn_legal_validity.commands._index import PACK_ENV, add_pack_arguments, fail, load_or_report
from vn_legal_validity.service import add_service_arguments


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    add_pack_arguments(parser)
    parser.add_argument("--http", action="store_true", help="streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1", help="bind address for --http (0.0.0.0 in a container)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--path", default="/mcp", help="endpoint path for --http")
    parser.add_argument("--stateless", action="store_true", help="stateless HTTP sessions (behind a load balancer)")
    parser.add_argument("--allowed-host", action="append", default=[], metavar="HOST[:PORT]",
                        help="turn on DNS-rebinding protection and allow this Host header (repeatable)")
    add_service_arguments(parser)


def run(args: argparse.Namespace, name: str) -> int:
    try:
        from vn_legal_validity.adapters.mcp import build_server, http_app
    except ImportError as e:  # pragma: no cover - the module itself imports nothing optional at import time
        return fail(name, f"needs the optional extra: pip install 'vn-legal-validity[mcp]' ({e.name} is missing)")
    from vn_legal_validity.pack import PackError
    from vn_legal_validity.service import (
        Auth,
        ConfigError,
        Metrics,
        configure_logging,
        holder_for,
        install_reload_signal,
        start_follower,
        uvicorn_options,
        warn_if_open,
    )

    auth = None
    if args.http:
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
    metrics = Metrics("mcp")
    try:
        server = build_server(holder, metrics=metrics)
    except RuntimeError as e:
        return fail(name, str(e))
    install_reload_signal(holder)
    try:
        start_follower(holder, args)
    except ConfigError as e:
        return fail(name, str(e))
    if not args.http:
        server.run()
        return 0
    security = None
    if args.allowed_host:
        from mcp.server.transport_security import TransportSecuritySettings

        security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=args.allowed_host)
    import uvicorn

    configure_logging(args.log_level, args.log_format)
    warn_if_open(auth, "mcp")
    app = http_app(server, holder, path=args.path, stateless=args.stateless, transport_security=security,
                   host=args.host, auth=auth, metrics=metrics, max_body_bytes=args.max_body_bytes)
    uvicorn.run(app, host=args.host, port=args.port, **uvicorn_options(args))
    return 0
