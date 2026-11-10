"""Reviewed agent model choices; identifiers are also exposed as OpenAPI enums.

Free tier describes the provider's API pricing, not account access or unlimited usage.
Only text models with function calling belong in this agent catalog.
"""

from dataclasses import dataclass
from enum import StrEnum


class Provider(StrEnum):
    GEMINI = "gemini"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    DEEPSEEK = "deepseek"
    GROQ = "groq"


class ModelId(StrEnum):
    GEMINI_38_FLASH = "gemini-3.8-flash"
    GEMINI_36_FLASH = "gemini-3.6-flash"
    GEMINI_35_FLASH_LITE = "gemini-3.5-flash-lite"
    GEMINI_31_FLASH_LITE = "gemini-3.1-flash-lite"
    GEMINI_3_FLASH_PREVIEW = "gemini-3-flash-preview"
    GEMINI_25_PRO = "gemini-2.5-pro"
    GEMINI_25_FLASH = "gemini-2.5-flash"
    GEMINI_25_FLASH_LITE = "gemini-2.5-flash-lite"
    GPT_61_SOL = "gpt-6.1-sol"
    GPT_6_ASTRA = "gpt-6-astra"
    GPT_6_LUNA = "gpt-6-luna"
    CLAUDE_FABLE_51 = "claude-fable-5-1"
    CLAUDE_OPUS_55 = "claude-opus-5-5"
    CLAUDE_SONNET_55 = "claude-sonnet-5-5"
    CLAUDE_HAIKU_55 = "claude-haiku-5-5"
    DEEPSEEK_FLASH = "deepseek-flash"
    DEEPSEEK_V4_PRO = "deepseek-v4-pro"
    GROQ_GPT_OSS_20B = "openai/gpt-oss-20b"
    GROQ_GPT_OSS_120B = "openai/gpt-oss-120b"


CATALOG_VERIFIED_AT = "2026-10-22"
DEFAULT_MODEL = ModelId.GEMINI_35_FLASH_LITE
PROVIDER_LABELS = {
    Provider.GEMINI: "Google Gemini (AI Studio)",
    Provider.OPENAI: "OpenAI",
    Provider.ANTHROPIC: "Anthropic",
    Provider.DEEPSEEK: "DeepSeek",
    Provider.GROQ: "Groq",
}
SOURCES = {
    Provider.GEMINI: "https://ai.google.dev/gemini-api/docs/pricing",
    Provider.OPENAI: "https://developers.openai.com/api/docs/models",
    Provider.ANTHROPIC: "https://platform.claude.com/docs/en/models/overview",
    Provider.DEEPSEEK: "https://api-docs.deepseek.com/quick_start/pricing/",
    Provider.GROQ: "https://console.groq.com/docs/models",
}


@dataclass(frozen=True)
class Model:
    id: ModelId
    provider: Provider
    label: str
    free_tier: bool = False
    preview: bool = False
    access_note: str | None = None


_LEGACY_GEMINI = "Google limits Gemini 2.5 access to projects that previously used these models."
MODELS = (
    Model(ModelId.GEMINI_38_FLASH, Provider.GEMINI, "Gemini 3.8 Flash", True),
    Model(ModelId.GEMINI_36_FLASH, Provider.GEMINI, "Gemini 3.6 Flash", True),
    Model(DEFAULT_MODEL, Provider.GEMINI, "Gemini 3.5 Flash-Lite", True),
    Model(ModelId.GEMINI_31_FLASH_LITE, Provider.GEMINI, "Gemini 3.1 Flash-Lite", True),
    Model(ModelId.GEMINI_3_FLASH_PREVIEW, Provider.GEMINI, "Gemini 3 Flash Preview", True, True),
    Model(
        ModelId.GEMINI_25_PRO, Provider.GEMINI, "Gemini 2.5 Pro", True, access_note=_LEGACY_GEMINI
    ),
    Model(
        ModelId.GEMINI_25_FLASH,
        Provider.GEMINI,
        "Gemini 2.5 Flash",
        True,
        access_note=_LEGACY_GEMINI,
    ),
    Model(
        ModelId.GEMINI_25_FLASH_LITE,
        Provider.GEMINI,
        "Gemini 2.5 Flash-Lite",
        True,
        access_note=_LEGACY_GEMINI,
    ),
    Model(ModelId.GPT_61_SOL, Provider.OPENAI, "GPT-6.1 Sol"),
    Model(ModelId.GPT_6_ASTRA, Provider.OPENAI, "GPT-6 Astra"),
    Model(ModelId.GPT_6_LUNA, Provider.OPENAI, "GPT-6 Luna"),
    Model(ModelId.CLAUDE_FABLE_51, Provider.ANTHROPIC, "Claude Fable 5.1"),
    Model(ModelId.CLAUDE_OPUS_55, Provider.ANTHROPIC, "Claude Opus 5.5"),
    Model(ModelId.CLAUDE_SONNET_55, Provider.ANTHROPIC, "Claude Sonnet 5.5"),
    Model(ModelId.CLAUDE_HAIKU_55, Provider.ANTHROPIC, "Claude Haiku 5.5"),
    Model(ModelId.DEEPSEEK_FLASH, Provider.DEEPSEEK, "DeepSeek Flash"),
    Model(ModelId.DEEPSEEK_V4_PRO, Provider.DEEPSEEK, "DeepSeek V4 Pro"),
    Model(
        ModelId.GROQ_GPT_OSS_20B,
        Provider.GROQ,
        "GPT-OSS 20B (Groq)",
        True,
        access_note="Available on Groq's Free Plan within account rate limits.",
    ),
    Model(
        ModelId.GROQ_GPT_OSS_120B,
        Provider.GROQ,
        "GPT-OSS 120B (Groq)",
        True,
        access_note="Available on Groq's Free Plan within account rate limits.",
    ),
)
MODEL_BY_ID = {model.id: model for model in MODELS}


def selected_model(model_id: str, provider: Provider | None = None) -> Model:
    model = MODEL_BY_ID.get(model_id)
    if model is None:
        raise ValueError("Select a supported model from the model catalog")
    if provider is not None and model.provider != provider:
        raise ValueError("The selected model does not belong to this provider")
    return model
