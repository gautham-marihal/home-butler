import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent

from home_butler.swiggy.tools import McpToolSession, SwiggyToolError

# The real MCP SDK against an in-process server shaped like Swiggy's (test inputs only)

server = MCPServer("test-instamart")


# The MCP server reads the tool schema from these type hints, so they stay
@server.tool()
def get_cart() -> dict:
    return {"items": [{"spinId": "s1", "quantity": 2}], "cartTotalAmount": "60.00"}


@server.tool()
def checkout(addressId: str) -> CallToolResult:  # Swiggy's argument name
    return CallToolResult(
        content=[TextContent(type="text", text="Minimum order not met")],
        structured_content={"success": False, "error": {"message": "Minimum order not met"}},
        is_error=True,
    )


# --------------------------------------------------
# 1. DATA AND ERRORS THROUGH THE SDK
# --------------------------------------------------


@pytest.mark.anyio
async def test_data_and_errors_through_the_sdk():
    async with Client(server) as client:
        session = McpToolSession(client)
        cart = await session.call("get_cart", {})
        assert cart["data"]["items"] == [{"spinId": "s1", "quantity": 2}]
        with pytest.raises(SwiggyToolError, match="Minimum order not met"):
            await session.call("checkout", {"addressId": "a1"})
