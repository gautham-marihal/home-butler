"""The real MCP SDK against an in-process server shaped like Swiggy's (test inputs only)."""

from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent

from home_butler.swiggy.tools import McpToolSession, SwiggyToolError

server = MCPServer("test-instamart")


@server.tool()
def get_cart() -> dict[str, Any]:
    return {"items": [{"spinId": "s1", "quantity": 2}], "cartTotalAmount": "60.00"}


@server.tool()
def checkout(addressId: str) -> CallToolResult:  # noqa: N803 (Swiggy's argument name)
    return CallToolResult(
        content=[TextContent(type="text", text="Minimum order not met")],
        structured_content={"success": False, "error": {"message": "Minimum order not met"}},
        is_error=True,
    )


@pytest.mark.anyio
async def test_data_and_errors_through_the_sdk() -> None:
    async with Client(server) as client:
        session = McpToolSession(client)
        cart = await session.call("get_cart", {})
        assert cart.data["items"] == [{"spinId": "s1", "quantity": 2}]
        with pytest.raises(SwiggyToolError, match="Minimum order not met"):
            await session.call("checkout", {"addressId": "a1"})
