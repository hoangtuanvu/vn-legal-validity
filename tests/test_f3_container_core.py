"""The Linux container checks: what an MCP client sees of the server (core area: adapters/mcp.py).

The container smokes initialized `vn-legal-validity mcp --http` from a client on Python 3.11-3.14: the answer's
`serverInfo` is `{"name": "vn-legal-validity", "version": ""}` (out/probe, every image). The MCP SDK takes the version
as `MCPServer(..., version=...)`; the adapter passes none, so a client, a registry or a log cannot tell 0.4.0 from
0.3.2. Synthetic index only (tests/fakes.py).
"""

from __future__ import annotations

import pytest

pytest.importorskip("mcp")
import anyio  # noqa: E402
from mcp import Client  # noqa: E402

import vn_legal_validity  # noqa: E402
from tests.fakes import FakeIndex  # noqa: E402
from vn_legal_validity.adapters.mcp import build_server  # noqa: E402


def test_an_mcp_client_sees_the_package_version_in_server_info() -> None:
    async def go():
        async with Client(build_server(FakeIndex())) as client:
            return client.server_info

    info = anyio.run(go)
    assert info.name == "vn-legal-validity"
    assert info.version == vn_legal_validity.__version__
