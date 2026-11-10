"""Validated ERP HTTP tool execution is implemented here."""

import asyncio
import ipaddress
import json
import logging
import re
import socket
import time
from urllib.parse import quote, urlsplit

import httpx
from jsonschema import Draft202012Validator, ValidationError
from jsonschema.exceptions import SchemaError

from app.core.config import get_settings
from app.integrations.crypto import decrypt_secret
from app.modules.connections.models import Connection
from app.modules.tools.models import Tool

PLACEHOLDER = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")
FIELD = re.compile(r"^[A-Za-z_][\w]*(?:\[\])?(?:\.[A-Za-z_][\w]*(?:\[\])?)*$")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
logger = logging.getLogger(__name__)


def validate_tool_config(schema: dict, path: str, fields: list[str]) -> None:
    if (
        schema.get("type") != "object"
        or not isinstance(schema.get("properties"), dict)
        or not isinstance(schema.get("required", []), list)
    ):
        raise ValueError("input_schema must define an object with properties")
    allowed = {
        "type",
        "properties",
        "required",
        "description",
        "enum",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "pattern",
        "default",
        "items",
    }
    if set(schema) - allowed:
        raise ValueError("Unsupported JSON Schema keyword")

    object_keywords = allowed | {"properties", "required"}

    def check(node: object, object_depth: int = 0):
        if not isinstance(node, dict):
            raise ValueError("Unsupported JSON Schema keyword")
        node_type = node.get("type")
        node_allowed = object_keywords if node_type == "object" else allowed
        if set(node) - node_allowed:
            raise ValueError("Unsupported JSON Schema keyword")
        if node_type not in {"object", "array", "string", "number", "integer", "boolean"}:
            raise ValueError("Unsupported JSON Schema type")
        if node_type == "object":
            if object_depth == 0:
                raise ValueError("Nested objects are supported only within tool input arrays")
            properties = node.get("properties")
            if not isinstance(properties, dict):
                raise ValueError("Object array items must define properties")
            required = node.get("required", [])
            if not isinstance(required, list) or any(
                not isinstance(name, str) or name not in properties for name in required
            ):
                raise ValueError("Object array item required must name its properties")
            if len(required) != len(set(required)):
                raise ValueError("Object array item required properties cannot repeat")
            for child in properties.values():
                check(child, object_depth - 1)
        if node_type == "array":
            items = node.get("items")
            if not isinstance(items, dict) or items.get("type") == "array":
                raise ValueError("Arrays must define scalar or object item schemas")
            check(items, object_depth)

    for prop in schema["properties"].values():
        check(prop, 2 if isinstance(prop, dict) and prop.get("type") == "array" else 0)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError("Invalid JSON Schema") from exc
    if (
        not path.startswith("/")
        or "?" in path
        or "#" in path
        or ".." in path
        or path.startswith("//")
    ):
        raise ValueError("url_template must be a safe path")
    for name in PLACEHOLDER.findall(path):
        prop = schema["properties"].get(name)
        if (
            name not in schema.get("required", [])
            or not prop
            or prop.get("type") not in {"string", "number", "integer"}
        ):
            raise ValueError(f"Placeholder {name} must be a required scalar property")
    if "{" in PLACEHOLDER.sub("", path) or "}" in PLACEHOLDER.sub("", path):
        raise ValueError("Invalid URL placeholder")
    for field in fields:
        parts = field.split("=")
        if len(parts) > 2 or not all(FIELD.fullmatch(part) for part in parts):
            raise ValueError("Invalid response_fields entry")


def trim_response(data: object, fields: list[str]) -> object:
    if not fields:
        return data
    output: dict = {}
    for field in fields:
        source, _, destination = field.partition("=")
        src_parts = source.split(".")
        dst_parts = (
            (destination.split(".") if "." in destination else src_parts[:-1] + [destination])
            if destination
            else src_parts
        )

        def copy(src: object, dst: dict, src_path: list[str], dst_path: list[str]) -> None:
            if not src_path or not isinstance(src, dict):
                return
            head, *rest = src_path
            target, *tail = dst_path
            key = head.removesuffix("[]")
            out_key = target.removesuffix("[]")
            if key not in src:
                return
            value = src[key]
            if head.endswith("[]") and isinstance(value, list):
                if not rest:
                    dst[out_key] = value
                    return
                items = dst.setdefault(out_key, [{} for _ in value])
                for original, item in zip(value, items):
                    copy(original, item, rest, tail)
            elif rest:
                copy(value, dst.setdefault(out_key, {}), rest, tail)
            else:
                dst[out_key] = value

        copy(data, output, src_parts, dst_parts)
    return output


async def _public_host(host: str) -> None:
    addresses = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("Private or reserved host")


async def fetch_erp(
    connection: Connection,
    path: str,
    fields: list[str],
    *,
    method: str = "GET",
    body: dict | None = None,
) -> dict:
    start = time.monotonic()
    dns_ms = http_ms = parse_ms = 0
    status = None
    response_bytes = 0
    try:
        base = urlsplit(connection.base_url)
        local_http = (
            get_settings().allow_insecure_local_connections
            and base.hostname is not None
            and base.hostname.lower() in LOCAL_HOSTS
        )
        if (
            (base.scheme != "https" and not local_http)
            or not base.hostname
            or base.username
            or base.password
            or base.query
            or base.fragment
        ):
            raise ValueError("Invalid ERP base URL")
        if (
            not path.startswith("/")
            or path.startswith("//")
            or ".." in path
            or "?" in path
            or "#" in path
            or "\\" in path
        ):
            raise ValueError("Invalid ERP path")
        if not local_http:
            dns_started = time.monotonic()
            await _public_host(base.hostname)
            dns_ms = int((time.monotonic() - dns_started) * 1000)
        secret = decrypt_secret(connection.encrypted_secret, connection.secret_key_version)
        headers = {}
        auth = None
        if connection.auth_type == "api_key_header":
            headers[connection.auth_header_name] = secret
        elif connection.auth_type == "bearer":
            headers["Authorization"] = f"Bearer {secret}"
        else:
            auth = httpx.BasicAuth(connection.auth_username, secret)
        url = connection.base_url.rstrip("/") + path
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("Unsupported ERP method")
        http_started = time.monotonic()
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10.0), follow_redirects=False, trust_env=False
        ) as client:
            async with client.stream(
                method,
                url,
                headers=headers,
                auth=auth,
                json=body if method in {"POST", "PUT", "PATCH", "DELETE"} else None,
            ) as response:
                status = response.status_code
                if status < 200 or status >= 300:
                    http_ms = int((time.monotonic() - http_started) * 1000)
                    return {
                        "ok": False,
                        "status_code": status,
                        "error": {"code": "erp_error", "message": "ERP returned an error"},
                    }
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > 256 * 1024:
                        http_ms = int((time.monotonic() - http_started) * 1000)
                        return {
                            "ok": False,
                            "error": {
                                "code": "response_too_large",
                                "message": "ERP response exceeds 256 KB",
                            },
                        }
        http_ms = int((time.monotonic() - http_started) * 1000)
        response_bytes = len(chunks)
        parse_started = time.monotonic()
        result = trim_response(json.loads(chunks), fields) if chunks else None
        parse_ms = int((time.monotonic() - parse_started) * 1000)
        return {
            "ok": True,
            "status_code": status,
            "duration_ms": int((time.monotonic() - start) * 1000),
            "raw_size_bytes": len(chunks),
            "truncated": False,
            "result": result,
        }
    except (httpx.HTTPError, OSError, ValueError, json.JSONDecodeError):
        return {"ok": False, "error": {"code": "erp_unreachable", "message": "ERP request failed"}}
    finally:
        logger.info(
            "erp_tool_timing dns_ms=%d http_ms=%d parse_ms=%d total_ms=%d "
            "status=%s response_bytes=%d",
            dns_ms,
            http_ms,
            parse_ms,
            int((time.monotonic() - start) * 1000),
            status,
            response_bytes,
        )


async def execute_tool(tool: Tool, arguments: dict, connection: Connection | None = None) -> dict:
    try:
        Draft202012Validator(tool.input_schema).validate(arguments)
    except ValidationError:
        return {"error": "invalid_arguments"}
    if tool.scope == "internal":
        from app.modules.tools.internal.compare_invoice_to_po import compare_invoice_to_po
        from app.modules.tools.internal.recalculate_invoice_total import recalculate_invoice_total

        handlers = {
            "compare_invoice_to_po": lambda x: compare_invoice_to_po(
                x["invoice"], x["purchaseOrder"], x.get("priceTolerancePercent", 0)
            ),
            "recalculate_invoice_total": lambda x: recalculate_invoice_total(x["invoice"]),
        }
        try:
            return handlers[tool.handler_key](arguments)
        except (KeyError, ValueError, TypeError):
            return {"error": "invalid_arguments"}
    if not connection or not connection.enabled:
        return {"error": "erp_unreachable"}

    try:
        path = build_path(tool.url_template, arguments)
    except (KeyError, ValueError):
        return {"error": "invalid_arguments"}
    path_args = set(PLACEHOLDER.findall(tool.url_template))
    request_body = (
        {key: value for key, value in arguments.items() if key not in path_args}
        if (tool.method or "GET") in {"POST", "PUT", "PATCH", "DELETE"}
        else None
    )
    result = await fetch_erp(
        connection,
        path,
        tool.response_fields,
        method=tool.method or "GET",
        body=request_body,
    )
    return (
        result["result"]
        if result["ok"]
        else {"error": result["error"]["code"], "status_code": result.get("status_code")}
    )


def build_path(template: str, arguments: dict) -> str:
    def replacement(match):
        value = str(arguments[match.group(1)])
        if any(part in value for part in ("/", "?", "#", "..", "\\")):
            raise ValueError("Invalid URL argument")
        return quote(value, safe="")

    return PLACEHOLDER.sub(replacement, template)
