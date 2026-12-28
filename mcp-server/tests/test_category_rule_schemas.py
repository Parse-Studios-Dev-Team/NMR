"""MCP category-rule tools declare account scope."""

from server import tool_definitions


def test_create_and_list_category_rule_schemas_include_account_scope() -> None:
    tools = {tool.name: tool.inputSchema for tool in tool_definitions()}
    create = tools["create_category_rule"]
    listed = tools["list_category_rules"]
    assert "account_id" in create["properties"]
    assert "is_global" in create["properties"]
    assert "match_text" in create["properties"]
    assert "category" in create["properties"]
    assert create["required"] == ["match_text", "category", "account_id"]
    assert "account_id" in listed["properties"]
    apply = tools["apply_rules"]
    categorize = tools["categorize_rows"]
    assert apply["required"] == ["account_id"]
    assert apply["properties"]["scope"]["enum"] == ["uncategorized", "all"]
    assert apply["properties"]["dry_run"]["type"] == "boolean"
    assert categorize["required"] == ["rows"]
    assert categorize["properties"]["rows"]["maxItems"] == 500
    assert categorize["properties"]["rows"]["items"]["required"] == ["id"]
