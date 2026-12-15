"""Classify provider rejections without returning any provider-supplied strings."""

import httpx

_HINTS = {
    "tool_arguments_invalid": (
        "The model generated invalid tool arguments. Check required fields, types and JSON."
    ),
    "tool_call_invalid": (
        "The model generated an invalid tool call. Check tool names and argument schemas."
    ),
    "tool_result_invalid": (
        "Check that each tool result follows its matching tool call and uses the same call ID."
    ),
    "tool_schema_invalid": (
        "Check the declared tool names and input schemas against the provider's requirements."
    ),
    "unsupported_feature": "Check whether the selected model supports the requested options.",
    "invalid_parameter": "Check the request parameters and their types for the selected model.",
    "context_limit": "Reduce the prompt, tool results or output token limit to fit the model.",
    "quota_exceeded": "Check the provider account's available credits and spending limits.",
    "rate_limited": "Check provider request and token rate limits.",
    "provider_access": "Check the server's provider credentials and model permissions.",
    "model_unavailable": "Check whether the selected model is available to this provider account.",
    "provider_unavailable": "Check the provider's service status.",
    "request_rejected": (
        "No specific cause was identified. Check the provider status code and request settings."
    ),
}


def _error_fields(response: httpx.Response) -> dict:
    # Do not parse unbounded bodies, HTML, or arbitrary nested data from upstream.
    if len(response.content) > 64 * 1024:
        return {}
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return {}
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, dict) else {}


def _text(value: object) -> str:
    return value[:1024].lower() if isinstance(value, str) else ""


def _category(response: httpx.Response) -> str:
    status = response.status_code
    if status in {401, 403}:
        return "provider_access"
    if status == 404:
        return "model_unavailable"
    if status >= 500:
        return "provider_unavailable"
    if status == 402:
        return "quota_exceeded"
    if status not in {400, 413, 422, 429}:
        return "request_rejected"

    error = _error_fields(response)
    codes = {_text(error.get(key)) for key in ("code", "type", "status")}
    if codes & {"insufficient_quota", "quota_exceeded", "billing_hard_limit_reached"}:
        return "quota_exceeded"
    if status == 429 or "rate_limit_exceeded" in codes:
        return "rate_limited"
    if codes & {"model_decommissioned", "model_not_found"}:
        return "model_unavailable"

    message = _text(error.get("message"))
    param = _text(error.get("param"))
    if status == 413 or "context_length_exceeded" in codes or "maximum context length" in message:
        return "context_limit"
    if codes & {"unsupported_parameter", "unsupported_value", "unsupported_feature"} or any(
        phrase in message
        for phrase in (
            "not supported",
            "does not support",
            "unsupported parameter",
            "is unsupported",
        )
    ):
        return "unsupported_feature"
    if "invalid_tool_result" in codes or any(
        phrase in message or phrase in param
        for phrase in ("tool_call_id", "tool_result", "tool result", "function_call_output")
    ):
        return "tool_result_invalid"

    # Groq may supply a structured reason alongside sensitive attempted arguments.
    # Never copy failed_generation, the error message or parameter names into an audit row.
    failed = error.get("failed_generation")
    reason = _text(failed.get("reason")) if isinstance(failed, dict) else ""
    if (
        "invalid_tool_arguments" in codes
        or ("parameters for tool" in message and "did not match schema" in message)
        or any(
            phrase in message or phrase in reason
            for phrase in (
                "tool call arguments",
                "arguments do not match",
                "arguments did not match",
            )
        )
    ):
        return "tool_arguments_invalid"
    if codes & {"tool_use_failed", "invalid_tool_call"} or any(
        phrase in message
        for phrase in (
            "invalid tool call generated",
            "failed to call a function",
            "tool call validation",
        )
    ):
        return "tool_call_invalid"
    if (
        "invalid_function_parameters" in codes
        or param.startswith(("tools[", "tools."))
        or "invalid schema for function" in message
    ):
        return "tool_schema_invalid"
    if (
        param
        or "invalid parameter" in message
        or codes & {"invalid_parameter", "invalid_argument", "invalid_value"}
    ):
        return "invalid_parameter"
    return "request_rejected"


def rejection_diagnostic(response: httpx.Response, error: str) -> dict[str, str]:
    """Keep the existing application error plus a fixed, safe diagnostic for run audits."""
    category = _category(response)
    return {"error": error, "diagnostic_code": category, "diagnostic_hint": _HINTS[category]}
