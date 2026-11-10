"""Incremental formatting and cleanup for model responses.

The provider layer may deliver a response as one value or as an async stream of
tokens.  ``Formater`` accepts either shape and keeps provider-specific parsing
out of the agent service.  Structured formats are buffered until the stream is
complete because valid JSON and a complete table cannot be determined from an
individual token.

The filename intentionally follows the public module name requested by the
application: ``formater.py``.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterable, AsyncIterator, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal


class ResponseFormat(StrEnum):
    """Output formats supported by the response formatter."""

    PLAIN_TEXT = "plain_text"
    MARKDOWN = "markdown"
    JSON = "json"
    TABLE = "table"


OutputFormat = ResponseFormat | Literal["plain", "text"]


@dataclass(frozen=True, slots=True)
class FormattedResponse:
    """A formatted response and the structured value recovered from it."""

    content: str
    format: ResponseFormat
    data: Any | None = None
    recovered: bool = False


_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FENCE = re.compile(r"^\s*```(?:json|markdown|md|text|plaintext)?\s*\n?|\n?\s*```\s*$", re.I)
_FENCED_CONTENT = re.compile(
    r"```(?:json|markdown|md|text|plaintext)?\s*\n(?P<content>.*?)\n?\s*```",
    re.I | re.S,
)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def _coerce_format(output_format: OutputFormat) -> ResponseFormat:
    if output_format in ("plain", "text"):
        return ResponseFormat.PLAIN_TEXT
    try:
        return ResponseFormat(output_format)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in ResponseFormat)
        raise ValueError(f"Unsupported response format; choose one of: {allowed}") from exc


def clean_response(value: str) -> str:
    """Remove transport noise and common Markdown wrappers without changing meaning."""

    cleaned = _CONTROL_CHARS.sub("", value.replace("\r\n", "\n").replace("\r", "\n"))
    cleaned = cleaned.strip()
    if cleaned.startswith("```") and cleaned.endswith("```"):
        cleaned = _FENCE.sub("", cleaned).strip()
    return re.sub(r"\n{3,}", "\n\n", cleaned)


def _json_candidate(value: str) -> tuple[str, bool]:
    """Extract the first complete JSON value, tolerating a surrounding explanation."""

    candidate = clean_response(value)
    fenced = _FENCED_CONTENT.search(candidate)
    if fenced:
        candidate = fenced.group("content").strip()
    if not candidate:
        return "", False

    decoder = json.JSONDecoder()
    for index, character in enumerate(candidate):
        if character not in "[{":
            continue
        try:
            _, end = decoder.raw_decode(candidate[index:])
        except json.JSONDecodeError:
            continue
        return candidate[index : index + end], index != 0 or end != len(candidate)
    return candidate, False


def parse_json_response(value: str) -> tuple[Any, bool]:
    """Parse ordinary or mildly malformed model JSON without executing model text."""

    candidate, recovered = _json_candidate(value)
    try:
        return json.loads(candidate), recovered
    except json.JSONDecodeError:
        repaired = _TRAILING_COMMA.sub(r"\1", candidate)
        if repaired != candidate:
            try:
                return json.loads(repaired), True
            except json.JSONDecodeError:
                pass

    # Always return valid JSON to callers even when the model returned prose or
    # irreparably malformed JSON.  The original text remains available to the user.
    return {"response": clean_response(value)}, True


def _markdown_cell(value: Any) -> str:
    if value is None:
        return ""
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return text.replace("|", "\\|").replace("\n", "<br>")


def _as_rows(data: Any) -> tuple[list[str], list[list[Any]]] | None:
    if isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
        headers = list(dict.fromkeys(key for item in data for key in item))
        return headers, [[item.get(header, "") for header in headers] for item in data]
    if isinstance(data, dict) and data and all(isinstance(item, dict) for item in data.values()):
        headers = list(dict.fromkeys(key for item in data.values() for key in item))
        rows = [
            [name, *[item.get(header, "") for header in headers]]
            for name, item in data.items()
        ]
        return ["key", *headers], rows
    return None


def _to_markdown_table(data: Any) -> str:
    rows = _as_rows(data)
    if rows is None:
        return f"| Response |\n| --- |\n| {_markdown_cell(data)} |"
    headers, values = rows
    lines = [
        f"| {' | '.join(_markdown_cell(header) for header in headers)} |",
        f"| {' | '.join('---' for _ in headers)} |",
    ]
    lines.extend(f"| {' | '.join(_markdown_cell(cell) for cell in row)} |" for row in values)
    return "\n".join(lines)


def format_response(
    value: str, output_format: OutputFormat = ResponseFormat.MARKDOWN
) -> FormattedResponse:
    """Clean and format a complete model response."""

    selected = _coerce_format(output_format)
    cleaned = clean_response(value)
    if selected is ResponseFormat.PLAIN_TEXT:
        return FormattedResponse(cleaned, selected, cleaned)
    if selected is ResponseFormat.MARKDOWN:
        return FormattedResponse(cleaned, selected, cleaned)

    data, recovered = parse_json_response(cleaned)
    if selected is ResponseFormat.JSON:
        return FormattedResponse(
            json.dumps(data, ensure_ascii=False, indent=2), selected, data, recovered
        )
    return FormattedResponse(_to_markdown_table(data), selected, data, recovered)


class Formater:
    """Consume model tokens incrementally and emit a cleaned final response."""

    def __init__(self, output_format: OutputFormat = ResponseFormat.MARKDOWN):
        self.output_format = _coerce_format(output_format)
        self._tokens: list[str] = []

    @property
    def text(self) -> str:
        """Return the received text before final formatting."""

        return "".join(self._tokens)

    def add_token(self, token: str) -> None:
        """Store one provider token. Tokens are never joined by the caller."""

        if not isinstance(token, str):
            raise TypeError("Response tokens must be strings")
        self._tokens.append(_CONTROL_CHARS.sub("", token))

    def finish(self) -> FormattedResponse:
        """Format all tokens received so far."""

        return format_response(self.text, self.output_format)

    async def format_stream(self, tokens: AsyncIterable[str]) -> AsyncIterator[str]:
        """Receive an async token stream and yield formatted output chunks.

        Plain text and Markdown can be forwarded immediately. JSON and tables
        are emitted once at the end so callers never receive invalid structured
        output; the input is still consumed one token at a time.
        """

        streamable = self.output_format in {
            ResponseFormat.PLAIN_TEXT,
            ResponseFormat.MARKDOWN,
        }
        async for token in tokens:
            self.add_token(token)
            if streamable:
                yield _CONTROL_CHARS.sub("", token).replace("\r\n", "\n").replace("\r", "\n")
        if not streamable:
            yield self.finish().content

    def format_iterable(self, tokens: Iterable[str]) -> FormattedResponse:
        """Convenience method for tests and synchronous provider adapters."""

        for token in tokens:
            self.add_token(token)
        return self.finish()


ResponseFormatter = Formater

