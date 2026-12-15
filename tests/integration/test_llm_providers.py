"""Exercise actual HTTP adapter serialization with provider-shaped responses."""

import json

import httpx
import pytest

from app.core.model_catalog import DEFAULT_MODEL, ModelId, Provider
from app.integrations import llm

TOOL = {
    "name": "get_invoice",
    "description": "Read an invoice",
    "input_schema": {
        "type": "object",
        "properties": {"id": {"type": "string"}},
        "required": ["id"],
        "additionalProperties": False,
    },
}


def mock_http(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(
        llm.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )


@pytest.mark.parametrize(
    "provider,model,host,path,header,payload",
    [
        (
            Provider.GEMINI,
            DEFAULT_MODEL,
            "generativelanguage.googleapis.com",
            ":generateContent",
            "x-goog-api-key",
            {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "ok"}]},
                        "finishReason": "STOP",
                    }
                ]
            },
        ),
        (
            Provider.OPENAI,
            ModelId.GPT_61_SOL,
            "api.openai.com",
            "/v1/responses",
            "authorization",
            {
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
            },
        ),
        (
            Provider.ANTHROPIC,
            ModelId.CLAUDE_SONNET_55,
            "api.anthropic.com",
            "/v1/messages",
            "x-api-key",
            {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"},
        ),
        (
            Provider.DEEPSEEK,
            ModelId.DEEPSEEK_FLASH,
            "api.deepseek.com",
            "/chat/completions",
            "authorization",
            {
                "choices": [
                    {"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
                ]
            },
        ),
        (
            Provider.GROQ,
            ModelId.GROQ_GPT_OSS_20B,
            "api.groq.com",
            "/chat/completions",
            "authorization",
            {
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 7, "completion_tokens": 2},
            },
        ),
    ],
)
async def test_provider_routing(monkeypatch, provider, model, host, path, header, payload):
    def handler(request):
        assert request.url.host == host
        assert request.url.path.endswith(path)
        assert request.headers[header].endswith("test-secret")
        assert "test-secret" not in str(request.url) + request.content.decode()
        assert "private system" in request.content.decode()
        return httpx.Response(200, json=payload)

    mock_http(monkeypatch, handler)
    result = await llm.generate(
        llm.ModelConfig(provider, model, "test-secret"),
        "private system",
        [{"role": "user", "content": "Check"}],
        [TOOL],
    )
    assert result["content"] == [{"type": "text", "text": "ok"}]
    assert result["stop_reason"] == "end_turn"


async def test_gemini_tool_round_trip_preserves_signature(monkeypatch):
    native = {
        "role": "model",
        "parts": [
            {"text": "private reasoning", "thought": True},
            {
                "functionCall": {
                    "id": "native-call",
                    "name": "get_invoice",
                    "args": {"id": "INV-1"},
                },
                "thoughtSignature": "opaque-signature",
            },
        ],
    }
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            assert (
                body["tools"][0]["functionDeclarations"][0]["parametersJsonSchema"]
                == TOOL["input_schema"]
            )
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": native, "finishReason": "STOP"}],
                    "usageMetadata": {
                        "promptTokenCount": 10,
                        "candidatesTokenCount": 2,
                        "thoughtsTokenCount": 3,
                    },
                },
            )
        assert body["contents"][1] == native
        response = body["contents"][2]["parts"][0]["functionResponse"]
        assert response == {
            "id": "native-call",
            "name": "get_invoice",
            "response": {"result": {"total": 20}},
        }
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": "Total 20"}]}, "finishReason": "STOP"}
                ]
            },
        )

    mock_http(monkeypatch, handler)
    config = llm.ModelConfig(Provider.GEMINI, DEFAULT_MODEL, "test")
    messages = [{"role": "user", "content": "Check INV-1"}]
    answer = await llm.generate(config, "system", messages, [TOOL])
    assert answer["usage"] == {"input_tokens": 10, "output_tokens": 5}
    assert len(answer["content"]) == 1
    messages.extend(
        [
            {
                "role": "assistant",
                "content": answer["content"],
                "provider_content": answer["provider_content"],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "native-call", "content": '{"total":20}'}
                ],
            },
        ]
    )
    assert (await llm.generate(config, "system", messages, [TOOL]))["content"][0][
        "text"
    ] == "Total 20"


def test_openai_and_deepseek_tool_round_trip():
    raw = [
        {"type": "reasoning", "id": "r", "encrypted_content": "opaque", "summary": []},
        {
            "type": "function_call",
            "id": "fc",
            "call_id": "c",
            "name": "get_invoice",
            "arguments": '{"id":"INV-1"}',
        },
    ]
    answer = llm._openai_answer({"status": "completed", "output": raw})
    messages = [
        {"role": "user", "content": "Check"},
        {"role": "assistant", "content": answer["content"], "provider_content": raw},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c", "content": "{}"}]},
    ]
    body = llm._openai_body(ModelId.GPT_61_SOL, "system", messages, [TOOL])
    assert body["store"] is False
    assert body["input"][1:3] == raw
    assert body["input"][-1] == {"type": "function_call_output", "call_id": "c", "output": "{}"}
    native = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c",
                "type": "function",
                "function": {"name": "get_invoice", "arguments": '{"id":"INV-1"}'},
            }
        ],
    }
    answer = llm._deepseek_answer(
        {
            "choices": [{"message": native, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 3},
        }
    )
    messages[1] = {"role": "assistant", "content": answer["content"], "provider_content": native}
    body = llm._deepseek_body(ModelId.DEEPSEEK_FLASH, "system", messages, [TOOL])
    assert body["messages"][2] == native
    assert body["messages"][-1] == {"role": "tool", "tool_call_id": "c", "content": "{}"}
    assert answer["usage"] == {"input_tokens": 4, "output_tokens": 3}


async def test_groq_tool_round_trip_preserves_chat_history(monkeypatch):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_invoice",
                                            "arguments": '{"id":"INV-1"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 3},
                },
            )
        assert body["messages"][-1] == {
            "role": "tool",
            "tool_call_id": "call-1",
            "content": '{"total":20}',
        }
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "Total 20"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 17, "completion_tokens": 4},
            },
        )

    mock_http(monkeypatch, handler)
    config = llm.ModelConfig(Provider.GROQ, ModelId.GROQ_GPT_OSS_20B, "test")
    answer = await llm.generate(config, "system", [{"role": "user", "content": "Check"}], [TOOL])
    assert answer["stop_reason"] == "tool_use"
    assert answer["usage"] == {"input_tokens": 11, "output_tokens": 3}
    messages = [
        {"role": "user", "content": "Check"},
        {
            "role": "assistant",
            "content": answer["content"],
            "provider_content": answer["provider_content"],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "call-1", "content": '{"total":20}'}
            ],
        },
    ]
    final = await llm.generate(config, "system", messages, [TOOL])
    assert final["content"] == [{"type": "text", "text": "Total 20"}]


@pytest.mark.parametrize(
    "status,code",
    [
        (401, "provider_auth_failed"),
        (403, "provider_auth_failed"),
        (429, "provider_rate_limited"),
        (404, "model_unavailable"),
        (500, "provider_request_failed"),
        (302, "provider_request_failed"),
    ],
)
async def test_provider_errors_are_sanitized(monkeypatch, status, code):
    mock_http(monkeypatch, lambda request: httpx.Response(status, text="sensitive provider body"))
    with pytest.raises(llm.ProviderError) as error:
        await llm.generate(llm.ModelConfig(Provider.GEMINI, DEFAULT_MODEL, "secret"), "", [], [])
    assert error.value.code == code
    assert "sensitive" not in str(error.value)


@pytest.mark.parametrize("payload", [[], None, {"candidates": [None]}, {"candidates": []}])
async def test_invalid_provider_response_is_safe(monkeypatch, payload):
    mock_http(monkeypatch, lambda request: httpx.Response(200, json=payload))
    with pytest.raises(llm.ProviderError):
        await llm.generate(llm.ModelConfig(Provider.GEMINI, DEFAULT_MODEL, "secret"), "", [], [])


@pytest.mark.parametrize(
    "status,error,expected",
    [
        (400, {"code": "tool_use_failed"}, "tool_call_invalid"),
        (400, {"message": "Invalid tool call generated"}, "tool_call_invalid"),
        (
            400,
            {"message": "parameters for tool private-test-value did not match schema"},
            "tool_arguments_invalid",
        ),
        (400, {"message": "property 'private-test-value' is unsupported"}, "unsupported_feature"),
        (
            400,
            {
                "message": "Invalid tool call generated",
                "failed_generation": {
                    "reason": "Tool call arguments are not valid JSON",
                    "attempted_arguments": "private-test-value",
                },
            },
            "tool_arguments_invalid",
        ),
        (400, {"message": "Missing tool_call_id: private-test-value"}, "tool_result_invalid"),
        (400, {"param": "tools[1].function.parameters"}, "tool_schema_invalid"),
        (400, {"code": "invalid_function_parameters"}, "tool_schema_invalid"),
        (400, {"code": "unsupported_parameter", "param": "tools"}, "unsupported_feature"),
        (400, {"param": "private-test-value"}, "invalid_parameter"),
        (400, {"code": "context_length_exceeded"}, "context_limit"),
        (400, {"code": "private-test-value"}, "request_rejected"),
        (
            400,
            {"type": "invalid_request_error", "message": "private-test-value"},
            "request_rejected",
        ),
        (400, {"code": [], "message": {}, "failed_generation": False}, "request_rejected"),
        (401, {}, "provider_access"),
        (404, {}, "model_unavailable"),
        (422, {"status": "INVALID_ARGUMENT"}, "invalid_parameter"),
        (429, {"type": "insufficient_quota"}, "quota_exceeded"),
        (429, {}, "rate_limited"),
        (503, {}, "provider_unavailable"),
    ],
)
async def test_provider_audit_classifies_without_echoing_response(
    monkeypatch, status, error, expected
):
    error["provider_extra"] = "private-test-value"
    mock_http(monkeypatch, lambda request: httpx.Response(status, json={"error": error}))
    events = []

    async def record(code, payload):
        events.append((code, payload))

    config = llm.ModelConfig(Provider.GROQ, ModelId.GROQ_GPT_OSS_20B, "mock-key")
    with pytest.raises(llm.ProviderError) as exc:
        await llm.generate(config, "private-test-value", [], [TOOL], on_response=record)
    assert len(events) == 1
    http_status, payload = events[0]
    assert http_status == status
    assert set(payload) == {"error", "diagnostic_code", "diagnostic_hint"}
    assert payload["error"] == exc.value.code
    assert payload["diagnostic_code"] == expected
    assert payload["diagnostic_hint"]
    assert "private-test-value" not in json.dumps(events) + str(exc.value)
    assert config.api_key not in json.dumps(events) + str(exc.value)


@pytest.mark.parametrize(
    "body",
    [
        b"<html>private-test-value</html>",
        b'{"error":"private-test-value"}',
        b'{"error":{"message":"invalid tool call generated"}}' + b" " * 65536,
        b"[" * 3000 + b"]" * 3000,
        b"\xff",
    ],
    ids=["html", "string", "too-large", "too-deep", "invalid-encoding"],
)
async def test_unreadable_rejection_retains_safe_status(monkeypatch, body):
    mock_http(monkeypatch, lambda request: httpx.Response(400, content=body))
    events = []

    async def record(status, payload):
        events.append((status, payload))

    config = llm.ModelConfig(Provider.GROQ, ModelId.GROQ_GPT_OSS_20B, "mock-key")
    with pytest.raises(llm.ProviderError) as exc:
        await llm.generate(config, "", [], [], on_response=record)
    assert exc.value.code == "provider_request_failed"
    assert events[0][0] == 400
    assert events[0][1]["diagnostic_code"] == "request_rejected"
    assert "private-test-value" not in json.dumps(events)
