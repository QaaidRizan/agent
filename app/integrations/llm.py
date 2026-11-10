"""Provider HTTP adapters using one tool-call shape for the bounded agent loop."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import httpx

from app.core.model_catalog import Provider, selected_model


@dataclass(frozen=True)
class ModelConfig:
    provider: Provider
    model: str
    api_key: str = field(repr=False)
    selection_id: UUID | None = None


class ProviderError(RuntimeError):
    """Only fixed messages may be persisted; never include provider error bodies."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _arguments(value: object) -> dict:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("Tool arguments must be an object")
    return value


def _call(call_id: str, name: str, arguments: object) -> dict:
    if not isinstance(call_id, str) or not call_id or not isinstance(name, str) or not name:
        raise ValueError("Invalid function call")
    return {"type": "tool_use", "id": call_id, "name": name, "input": _arguments(arguments)}


def _gemini_body(system: str, messages: list[dict], tools: list[dict]) -> dict:
    contents, calls = [], {}
    for message in messages:
        content = message["content"]
        if message["role"] == "assistant":
            for block in content:
                if block["type"] == "tool_use":
                    calls[block["id"]] = block
            # Preserve full model parts, including thought signatures and native call IDs.
            contents.append(message["provider_content"])
        elif isinstance(content, str):
            contents.append({"role": "user", "parts": [{"text": content}]})
        else:
            parts = []
            for result in content:
                call = calls[result["tool_use_id"]]
                response = {
                    "name": call["name"],
                    "response": {"result": json.loads(result["content"])},
                }
                if call.get("native_id"):
                    response["id"] = call["native_id"]
                parts.append({"functionResponse": response})
            contents.append({"role": "user", "parts": parts})
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": {"maxOutputTokens": 8192},
    }
    if tools:
        body["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "parametersJsonSchema": t["input_schema"],
                    }
                    for t in tools
                ]
            }
        ]
    return body


def _gemini_answer(data: dict) -> dict:
    candidates = data.get("candidates", [])
    if not candidates:
        raise ProviderError("model_response_blocked", "The model did not return a usable response")
    candidate = candidates[0]
    native = candidate.get("content", {"role": "model", "parts": []})
    blocks = []
    for part in native.get("parts", []):
        if "functionCall" in part:
            function = part["functionCall"]
            call = _call(
                function.get("id") or str(uuid4()), function["name"], function.get("args", {})
            )
            call["native_id"] = function.get("id")
            blocks.append(call)
        elif "text" in part and not part.get("thought"):
            blocks.append({"type": "text", "text": part["text"]})
    usage = data.get("usageMetadata", {})
    finish = candidate.get("finishReason")
    return {
        "content": blocks,
        "provider_content": native,
        "stop_reason": "end_turn"
        if finish == "STOP"
        else "max_tokens"
        if finish == "MAX_TOKENS"
        else "blocked",
        "usage": {
            "input_tokens": usage.get("promptTokenCount", 0),
            "output_tokens": usage.get("candidatesTokenCount", 0)
            + usage.get("thoughtsTokenCount", 0),
        },
    }


def _openai_body(model: str, system: str, messages: list[dict], tools: list[dict]) -> dict:
    items = []
    for message in messages:
        if message["role"] == "assistant":
            items.extend(message["provider_content"])
        elif isinstance(message["content"], str):
            items.append({"role": "user", "content": message["content"]})
        else:
            items.extend(
                {
                    "type": "function_call_output",
                    "call_id": result["tool_use_id"],
                    "output": result["content"],
                }
                for result in message["content"]
            )
    return {
        "model": model,
        "instructions": system,
        "input": items,
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "max_output_tokens": 8192,
        "tools": [
            {
                "type": "function",
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
                "strict": False,
            }
            for t in tools
        ],
    }


def _openai_answer(data: dict) -> dict:
    native, blocks = data.get("output", []), []
    for item in native:
        if item["type"] == "function_call":
            blocks.append(_call(item["call_id"], item["name"], item["arguments"]))
        elif item["type"] == "message":
            blocks.extend(
                {"type": "text", "text": p["text"]}
                for p in item.get("content", [])
                if p["type"] == "output_text"
            )
    finish = data.get("status")
    return {
        "content": blocks,
        "provider_content": native,
        "usage": data.get("usage") or {},
        "stop_reason": "end_turn"
        if finish == "completed"
        else "max_tokens"
        if (data.get("incomplete_details") or {}).get("reason") == "max_output_tokens"
        else "blocked",
    }


def _deepseek_body(model: str, system: str, messages: list[dict], tools: list[dict]) -> dict:
    converted = [{"role": "system", "content": system}]
    for message in messages:
        if message["role"] == "assistant":
            converted.append(message["provider_content"])
        elif isinstance(message["content"], str):
            converted.append({"role": "user", "content": message["content"]})
        else:
            converted.extend(
                {"role": "tool", "tool_call_id": r["tool_use_id"], "content": r["content"]}
                for r in message["content"]
            )
    body = {
        "model": model,
        "messages": converted,
        "max_tokens": 8192,
        "thinking": {"type": "disabled"},
    }
    if tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in tools
        ]
    return body


def _deepseek_answer(data: dict) -> dict:
    choice = data["choices"][0]
    native, blocks = choice["message"], []
    if native.get("content"):
        blocks.append({"type": "text", "text": native["content"]})
    for call in native.get("tool_calls") or []:
        blocks.append(_call(call["id"], call["function"]["name"], call["function"]["arguments"]))
    usage = data.get("usage", {})
    finish = choice.get("finish_reason")
    return {
        "content": blocks,
        "provider_content": native,
        "usage": {
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
        },
        "stop_reason": "end_turn"
        if finish in {"stop", "tool_calls"}
        else "max_tokens"
        if finish == "length"
        else "blocked",
    }


def _groq_body(model: str, system: str, messages: list[dict], tools: list[dict]) -> dict:
    converted = [{"role": "system", "content": system}]
    for message in messages:
        if message["role"] == "assistant":
            converted.append(message["provider_content"])
        elif isinstance(message["content"], str):
            converted.append({"role": "user", "content": message["content"]})
        else:
            converted.extend(
                {
                    "role": "tool",
                    "tool_call_id": result["tool_use_id"],
                    "content": result["content"],
                }
                for result in message["content"]
            )
    body = {"model": model, "messages": converted, "max_tokens": 8192}
    if tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["input_schema"],
                },
            }
            for tool in tools
        ]
    return body


def _groq_answer(data: dict) -> dict:
    choice = data["choices"][0]
    native, blocks = choice["message"], []
    if native.get("content"):
        blocks.append({"type": "text", "text": native["content"]})
    for call in native.get("tool_calls") or []:
        function = call["function"]
        blocks.append(_call(call["id"], function["name"], function["arguments"]))
    usage = data.get("usage", {})
    finish = choice.get("finish_reason")
    return {
        "content": blocks,
        "provider_content": native,
        "usage": {
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
        },
        "stop_reason": "end_turn"
        if finish == "stop"
        else "tool_use"
        if finish == "tool_calls"
        else "max_tokens"
        if finish == "length"
        else "blocked",
    }


async def generate(
    config: ModelConfig,
    system: str,
    messages: list[dict],
    tools: list[dict],
    *,
    on_request: Callable[[str, dict], Awaitable[None]] | None = None,
    on_response: Callable[[int, object], Awaitable[None]] | None = None,
) -> dict:
    selected_model(config.model, config.provider)
    if not config.api_key:
        raise ProviderError("provider_not_configured", "Configure an API key for this provider")
    if config.provider == Provider.GEMINI:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{config.model}:generateContent"
        headers = {"x-goog-api-key": config.api_key}
        body = _gemini_body(system, messages, tools)
        normalize = _gemini_answer
    elif config.provider == Provider.OPENAI:
        url = "https://api.openai.com/v1/responses"
        headers = {"Authorization": f"Bearer {config.api_key}"}
        body = _openai_body(config.model, system, messages, tools)
        normalize = _openai_answer
    elif config.provider == Provider.DEEPSEEK:
        url = "https://api.deepseek.com/chat/completions"
        headers = {"Authorization": f"Bearer {config.api_key}"}
        body = _deepseek_body(config.model, system, messages, tools)
        normalize = _deepseek_answer
    elif config.provider == Provider.GROQ:
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {config.api_key}"}
        body = _groq_body(config.model, system, messages, tools)
        normalize = _groq_answer
    else:
        url = "https://api.anthropic.com/v1/messages"
        headers = {"x-api-key": config.api_key, "anthropic-version": "2023-06-01"}
        body = {
            "model": config.model,
            "system": system,
            "max_tokens": 8192,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
        }
        if tools:
            body["tools"] = tools
        normalize = dict
    try:
        if on_request:
            await on_request(url, body)
        async with httpx.AsyncClient(
            timeout=60.0, trust_env=False, follow_redirects=False
        ) as client:
            response = await client.post(url, headers=headers, json=body)
        if response.status_code == 429:
            if on_response:
                await on_response(429, {"error": "provider_rate_limited"})
            raise ProviderError("provider_rate_limited", "Provider quota or rate limit reached")
        if response.status_code in {401, 403}:
            if on_response:
                await on_response(response.status_code, {"error": "provider_auth_failed"})
            raise ProviderError(
                "provider_auth_failed", "Provider rejected the API key or model access"
            )
        if response.status_code == 404:
            if on_response:
                await on_response(404, {"error": "model_unavailable"})
            raise ProviderError(
                "model_unavailable", "The selected model is unavailable for this API key"
            )
        if response.status_code < 200 or response.status_code >= 300:
            if on_response:
                await on_response(response.status_code, {"error": "provider_request_failed"})
            raise ProviderError(
                "provider_request_failed", "The provider rejected the model request"
            )
        try:
            normalized = normalize(response.json())
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            if on_response:
                await on_response(response.status_code, {"error": "provider_response_invalid"})
            raise ProviderError(
                "provider_response_invalid", "The model returned an invalid response"
            ) from None
        if on_response:
            # Keep the assistant's visible answer/tool calls; omit provider-private reasoning.
            await on_response(
                response.status_code,
                {
                    "content": normalized.get("content", []),
                    "stop_reason": normalized.get("stop_reason"),
                    "usage": normalized.get("usage", {}),
                },
            )
        return normalized
    except httpx.TimeoutException:
        raise ProviderError("provider_timeout", "The model provider timed out") from None
    except httpx.HTTPError:
        raise ProviderError("provider_unreachable", "Cannot reach the model provider") from None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ProviderError(
            "provider_response_invalid", "The model returned an invalid response"
        ) from None
