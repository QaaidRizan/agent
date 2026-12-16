"""One-field draft changes for the explicitly configured development ERP.

The model never gets a PUT definition. Build the replacement from a verified
snapshot; retain only hashes and the requested edit between turns. This ERP has
no conditional PUT: re-reading limits, but cannot eliminate, concurrent edits.
"""

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from jsonschema import Draft202012Validator

from app.core.config import Settings
from app.core.security import Ctx
from app.modules.agents.models import Agent
from app.modules.connections.models import Connection
from app.modules.tools.models import Tool

CLIENT = UUID("94e2ec6e-f59d-4e72-b46e-a894db53b78a")
AGENT = UUID("a7a8e44c-81be-47de-b64e-ac0ca198006a")
READ = UUID("4349b23a-6188-4781-bbe0-ec26f1e9fc15")
WRITE = UUID("312f012e-7986-45ec-af4c-4940ab4daf09")
DATE_WRITE = UUID("a21714e4-d82c-434f-9f97-9cec8b1a57b9")
CONNECTION = UUID("ee1dbc36-4674-4241-a2bf-a0d48791951a")
DESTINATION = "http://127.0.0.1:8001"
ROUTE = "/api/purchase-orders/{purchase_order_id}"
PREVIEW = "preview_draft_order_change"
ID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
FIELDS = {
    "order_number": "orderNumber",
    "order_date": "orderDate",
    "currency": "currency",
    "discount_total": "discountTotal",
    "tax_total": "taxTotal",
}
LINE_FIELDS = {"quantity": "quantity", "unit": "unit", "agreed_unit_price": "agreedUnitPrice"}
DECIMAL_FIELDS = {"discount_total", "tax_total", "quantity", "agreed_unit_price"}

PREVIEW_TOOL = {
    "name": PREVIEW,
    "description": (
        "Preview a single explicit change to a draft purchase order. Never writes. "
        "Use only the user's exact order UUID, field and new value. Supply current only "
        "if the user provided an old value. Dates: YYYY-MM-DD. For a line edit, use "
        "the exact user-specified line UUID. Ask for clarification if anything is ambiguous. "
        "Do not equate delivery date with order date, or offer price with agreed unit price."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "purchase_order_id": {"type": "string"},
            "field": {"type": "string", "enum": [*FIELDS, *LINE_FIELDS]},
            "target": {"type": "string"},
            "current": {"type": "string"},
            "line_id": {"type": "string"},
        },
        "required": ["purchase_order_id", "field", "target"],
        "additionalProperties": False,
    },
}


class CannotPreview(ValueError):
    """Only fixed, display-safe explanations, never ERP or provider errors."""


def _digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class Sandbox:
    lookup: Tool
    update: Tool
    connection: Connection
    fingerprint: str


def sandbox(
    settings: Settings, ctx: Ctx, agent: Agent, tools: list[Tool], connection: Connection | None
) -> Sandbox | None:
    if not (
        settings.agent_chat_enabled
        and (settings.agent_chat_sandbox_writes or settings.agent_chat_sandbox_date_patch)
        and not settings.auth_enabled
        and settings.allow_insecure_local_connections
        and ctx.user_id == settings.development_user_id
        and ctx.role == "admin"
        and ctx.client_id == agent.client_id == CLIENT
        and agent.id == AGENT
        and agent.enabled
        and connection
        and connection.enabled
        and connection.id == CONNECTION
        and connection.client_id == CLIENT
        and connection.base_url == DESTINATION
    ):
        return None
    by_id = {tool.id: tool for tool in tools}
    lookup = by_id.get(READ)
    update = by_id.get(DATE_WRITE if settings.agent_chat_sandbox_date_patch else WRITE)
    if not lookup or not update:
        return None
    parts = [
        str(ctx.user_id),
        str(CLIENT),
        str(AGENT),
        str(agent.updated_at),
        str(CONNECTION),
        connection.base_url,
        str(connection.updated_at),
        connection.auth_type,
        connection.secret_key_version,
    ]
    update_method = "PATCH" if update.id == DATE_WRITE else "PUT"
    for tool, method, kind in ((lookup, "GET", "read"), (update, update_method, "write")):
        if not (
            tool.enabled
            and tool.scope == "client"
            and tool.client_id == CLIENT
            and tool.type == kind
            and tool.method == method
            and tool.connection_id == CONNECTION
            and tool.url_template == ROUTE
            and not tool.handler_key
            and all("=" not in field for field in tool.response_fields)
        ):
            return None
        if method == "PATCH" and (
            set(tool.input_schema.get("properties", {})) != {"purchase_order_id", "order_date"}
            or set(tool.input_schema.get("required", [])) != {"purchase_order_id", "order_date"}
        ):
            return None
        parts.extend(
            [
                str(tool.id),
                tool.name,
                tool.method,
                tool.url_template,
                tool.input_schema,
                tool.response_fields,
                str(tool.updated_at),
            ]
        )
    return Sandbox(lookup, update, connection, _digest(parts))


def _normal(field: str, value: str) -> str:
    if isinstance(value, str):
        if field == "order_date" and re.fullmatch(r"\d{4}-\d\d-\d\d", value):
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                pass
        if field == "currency" and re.fullmatch("[A-Za-z]{3}", value):
            return value.upper()
        if field in {"order_number", "unit"} and re.fullmatch(r"[A-Za-z0-9][\w./-]{0,63}", value):
            return value
        if field in DECIMAL_FIELDS and re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,8})?", value):
            amount = Decimal(value)
            if field in {"discount_total", "tax_total"} and amount != amount.quantize(
                Decimal(".01")
            ):
                raise CannotPreview("Use at most two decimal places for order totals.")
            if field != "quantity" or amount > 0:
                return format(amount.normalize(), "f")
    raise CannotPreview("Check the field and value. Use YYYY-MM-DD for dates or a decimal amount.")


def validate_intent(intent: dict) -> None:
    if not Draft202012Validator(PREVIEW_TOOL["input_schema"]).is_valid(intent):
        raise CannotPreview("Specify one supported order field and the new value.")
    if not re.fullmatch(ID, intent["purchase_order_id"]):
        raise CannotPreview("What is the exact purchase order UUID?")
    if intent["field"] in LINE_FIELDS:
        if not re.fullmatch(ID, intent.get("line_id", "")):
            raise CannotPreview("Which order line? Please give its exact line UUID.")
    elif "line_id" in intent:
        raise CannotPreview("Name either one order field or one line field, not both.")
    _normal(intent["field"], intent["target"])
    if "current" in intent:
        _normal(intent["field"], intent["current"])


def direct_command(content: str) -> dict:
    """Only a full, deliberate, single-line user command can request direct execution."""
    match = re.fullmatch(
        rf"/change (?P<purchase_order_id>{ID}) (?P<field>[a-z_]+) "
        r"from (?P<current>[a-zA-Z0-9./_-]{1,64}) to (?P<target>[a-zA-Z0-9./_-]{1,64})",
        content,
    )
    if not match or match["field"] not in FIELDS:
        raise CannotPreview(
            "For one draft order use /change <order-uuid> <field> from <current> to <new>. "
            "Fields: order_date, order_number, currency, tax_total or discount_total. "
            "For a line change, ask in words and include the line UUID."
        )
    intent = match.groupdict()
    intent["purchase_order_id"] = intent["purchase_order_id"].lower()
    validate_intent(intent)
    return intent


def exact_and_unlinked(before: dict, intent: dict) -> bool:
    """Called after prepare(). No silent full-line replacements or price recalculations."""
    field = intent["field"]
    return (
        field in FIELDS
        and _normal(field, intent["current"]) == _normal(field, before[FIELDS[field]])
        and not any(line["priceId"] for line in before["lines"])
    )


def _mentioned_fields(text: str) -> set[str]:
    # Cover snake_case, camelCase and ordinary field labels. Do not interpret an
    # offer price as a unit price, or a delivery date as the date of the order.
    pattern = r"\b(?:delivery[ _-]?date|(?:offer|product|selling)[ _-]?price)\b"
    if re.search(pattern, text, re.I):
        raise CannotPreview("Specify the exact field. Delivery and offer fields are unsupported.")
    fields = set()
    for name in (*FIELDS, *LINE_FIELDS):
        pattern = name.replace("_", "[ _-]?")
        if name == "unit":
            pattern += r"(?![ _-]?price)"
        if re.search(rf"\b{pattern}\b", text, re.I):
            fields.add(name)
    return fields


def grounded_intent(intent: dict, user_messages: list[str]) -> dict:
    """Model text, prior assistant messages and ERP data are not user intent."""
    validate_intent(intent)
    recent = [text for text in user_messages if re.search(ID, text)]
    proposed = {intent["purchase_order_id"].lower()}
    if "line_id" in intent:
        proposed.add(intent["line_id"].lower())
    if not recent or set(re.findall(ID, recent[-1].lower())) != proposed:
        raise CannotPreview("Please specify one order UUID and, for a line edit, its line UUID.")
    # Never turn a provider's guessed order date, unit price or target into a
    # confirmation. Accept a follow-up supplying an ID or a missing value.
    current = user_messages[-1]
    fields = _mentioned_fields(current)
    if not fields and len(user_messages) > 1:
        fields = _mentioned_fields(user_messages[-2])
    if fields != {intent["field"]}:
        raise CannotPreview(
            "Name one exact field, such as order date or tax total, and its target."
        )
    source = current
    if re.fullmatch(rf"(?:order |id )?{ID}[.!]?", current, re.I) and len(user_messages) > 1:
        source = user_messages[-2] + " " + current
    for key in ("target", "current"):
        if key in intent:
            value = re.escape(intent[key])
            if not re.search(rf"(?<![\w./-]){value}(?![\w/-]|\.\w)", source, re.I):
                raise CannotPreview("Please give the exact current and new values for this field.")
    return {**intent, "purchase_order_id": intent["purchase_order_id"].lower()}


def _body(order: dict) -> dict:
    lines = []
    for line in order["lines"]:
        row = {"product_id": line["productId"], "agreed_terms": line["agreedTerms"]}
        row.update({field: line[key] for field, key in LINE_FIELDS.items()})
        for field, key in (("price_id", "priceId"), ("supplier_product_id", "supplierProductId")):
            if line[key] is not None:
                row[field] = line[key]
        lines.append(row)
    return {
        "purchase_order_id": order["id"],
        "supplier_id": order["supplierId"],
        "lines": lines,
        **{field: order[key] for field, key in FIELDS.items()},
    }


def _check_record(order: dict, order_id: str) -> None:
    if not isinstance(order, dict) or order.get("id") != order_id:
        if isinstance(order, dict) and order.get("status_code") == 404:
            raise CannotPreview("I couldn't find this purchase order. Check the order ID.")
        raise CannotPreview("I couldn't verify this purchase order. Check the ID and try again.")
    if order.get("status") != "DRAFT":
        raise CannotPreview("Only draft purchase orders can be changed here.")
    try:
        if not order["organizationId"] or not order["updatedAt"] or not order["lines"]:
            raise ValueError
        line_ids = set()
        for n, line in enumerate(order["lines"], start=1):
            if (
                not re.fullmatch(ID, line["id"])
                or line["id"] in line_ids
                or line["purchaseOrderId"] != order_id
                or line["lineNumber"] != n
                or not isinstance(line["agreedTerms"], dict)
            ):
                raise ValueError
            line_ids.add(line["id"])
        _body(order)
    except (KeyError, TypeError, ValueError) as exc:
        raise CannotPreview("The ERP did not return a complete, unambiguous order.") from exc


def prepare(scope: Sandbox, order: dict, intent: dict) -> tuple[dict, dict]:
    """Reconstruct exactly one edit from a fresh server lookup. Never trust a model PUT."""
    validate_intent(intent)
    _check_record(order, intent["purchase_order_id"])
    if scope.update.method == "PATCH":
        if intent["field"] != "order_date":
            raise CannotPreview("This test Chat can only change the order date.")
        current = _normal("order_date", order["orderDate"])
        if "current" in intent and _normal("order_date", intent["current"]) != current:
            raise CannotPreview(
                f"The order date is {current}. "
                "Restate the change using that date. No update was sent."
            )
        target = _normal("order_date", intent["target"])
        if target == current:
            raise CannotPreview("The requested value already matches the ERP. No update is needed.")
        args = {"purchase_order_id": order["id"], "order_date": target}
        if not Draft202012Validator(scope.update.input_schema).is_valid(args):
            raise CannotPreview("This order doesn't match the saved date tool's input schema.")
        return {
            "version": 1,
            "intent": intent,
            "scope": scope.fingerprint,
            "snapshot": _digest(order),
            "body_hash": _digest(args),
            "description": (
                f"Test order {order['id']}: change order date from {current} to {target}?"
            ),
        }, args
    body = _body(order)
    field = intent["field"]
    label = field.replace("_", " ")
    target = _normal(field, intent["target"])
    section = body
    warning = ""
    if field in LINE_FIELDS:
        line_id = intent["line_id"].lower()
        index = next((i for i, line in enumerate(order["lines"]) if line["id"] == line_id), None)
        if index is None:
            raise CannotPreview("That line isn't on the selected order. Check its line UUID.")
        section = body["lines"][index]
        if field == "agreed_unit_price" and section.get("price_id"):
            raise CannotPreview("This line uses a linked price. The order tool cannot override it.")
        label = f"line {index + 1} ({line_id}) {label}"
        warning += " The ERP replaces the order's line IDs when line details change."
    if any(line.get("price_id") for line in body["lines"]):
        warning += " The ERP recalculates linked prices."
    current = _normal(field, section[field])
    if current == target:
        raise CannotPreview("The requested value already matches the ERP. No update is needed.")
    expected = _normal(field, intent.get("current", current))
    mismatch = f" You supplied {expected} as the current value." if expected != current else ""
    section[field] = target
    if not Draft202012Validator(scope.update.input_schema).is_valid(body):
        raise CannotPreview("This order doesn't match the saved update tool's input schema.")
    description = (
        f"Test order {order['id']}: change {label} from {current} to {target}?{mismatch}{warning}"
    )
    proposal = {
        "version": 1,
        "intent": intent,
        "scope": scope.fingerprint,
        "snapshot": _digest(order),
        "body_hash": _digest(body),
        "description": description,
    }
    return proposal, body


def verified(before: dict, after: dict, body: dict) -> bool:
    """Confirm all represented order/line values, not just a successful HTTP code."""
    try:
        _check_record(after, body["purchase_order_id"])
        if body.keys() == {"purchase_order_id", "order_date"}:
            expected = {**before, "orderDate": body["order_date"]}
            return (
                {k: v for k, v in after.items() if k != "updatedAt"}
                == {k: v for k, v in expected.items() if k != "updatedAt"}
            )
        if before["organizationId"] != after["organizationId"]:
            return False
        body = copy.deepcopy(body)
        actual = _body(after)
        if _body(before)["lines"] == body["lines"]:
            if [x["id"] for x in before["lines"]] != [x["id"] for x in after["lines"]]:
                return False
        for data in (body, actual):
            for section in (data, *data["lines"]):
                for key in DECIMAL_FIELDS & section.keys():
                    section[key] = _normal(key, section[key])
        return body == actual
    except (KeyError, ValueError, TypeError):
        return False
