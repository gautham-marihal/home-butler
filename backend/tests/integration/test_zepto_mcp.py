import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent

from home_butler.zepto.tools import McpToolSession, ZeptoToolError

# The real MCP SDK against an in-process server shaped like Zepto's (test inputs only)

server = MCPServer("test-zepto")


# The MCP server reads the tool schema from these type hints, so they stay
@server.tool()
def view_cart() -> dict:
    return {"items": [], "isEmpty": True, "totalItems": 0}


@server.tool()
def get_past_order_items() -> CallToolResult:
    # Zepto answers this one in words only
    words = "Found 1 unique products from past orders:\n\n1. Test Milk (ordered in 2 orders)"
    return CallToolResult(content=[TextContent(type="text", text=words)])


@server.tool()
def get_payment_methods() -> CallToolResult:
    text = "Error: Your cart is empty. Please add items using update_cart first."
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


# --------------------------------------------------
# 1. DATA, WORDS AND ERRORS THROUGH THE SDK
# --------------------------------------------------


@pytest.mark.anyio
async def test_data_words_and_errors_through_the_sdk():
    async with Client(server) as client:
        session = McpToolSession(client)
        cart = await session.call("view_cart", {})
        assert cart["data"] == {"items": [], "isEmpty": True, "totalItems": 0}

        past = await session.call("get_past_order_items", {})
        assert past["data"] is None
        assert "Test Milk" in past["message"]

        with pytest.raises(ZeptoToolError, match="Your cart is empty"):
            await session.call("get_payment_methods", {})
