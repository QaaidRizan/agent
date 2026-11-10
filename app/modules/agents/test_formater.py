"""Tests for token-aware response cleanup and formatting."""

import pytest

from app.modules.agents.formater import Formater, ResponseFormat, format_response


def test_plain_text_is_cleaned_without_losing_meaning():
    result = format_response("```text\nHello\r\n\r\n\r\nworld\n```", "plain")

    assert result.content == "Hello\n\nworld"


def test_malformed_json_with_trailing_comma_is_recovered():
    result = format_response('Here is the data:\n```json\n{"ok": true,}\n```', "json")

    assert result.recovered is True
    assert result.data == {"ok": True}
    assert '"ok": true' in result.content


def test_json_that_cannot_be_repaired_remains_valid_json():
    result = format_response("not valid json", ResponseFormat.JSON)

    assert result.data == {"response": "not valid json"}


def test_list_of_objects_is_rendered_as_a_markdown_table():
    result = format_response('[{"name": "Ada", "total": 12}, {"name": "Lin", "total": 9}]', "table")

    assert "| name | total |" in result.content
    assert "| Ada | 12 |" in result.content
    assert "| Lin | 9 |" in result.content


def test_tokens_are_consumed_individually_for_plain_text():
    formatter = Formater("plain")
    formatter.add_token("Hel")
    formatter.add_token("lo")

    assert formatter.text == "Hello"
    assert formatter.finish().content == "Hello"


@pytest.mark.asyncio
async def test_markdown_stream_yields_each_received_token():
    async def tokens():
        for token in ("# ", "Hello", "\r\n", "world"):
            yield token

    chunks = [chunk async for chunk in Formater("markdown").format_stream(tokens())]

    assert chunks == ["# ", "Hello", "\n", "world"]
