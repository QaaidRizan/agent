"""Redaction shared by application logs and persisted run steps."""

SENSITIVE_KEYS = frozenset(
    {"api_key", "authorization", "encrypted_secret", "password", "secret", "token"}
)


def redact(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: ("[REDACTED]" if _sensitive_key(key) else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def _sensitive_key(value: str) -> bool:
    normalized = "".join(char for char in value.lower() if char.isalnum())
    return (
        normalized in {
            "apikey", "authorization", "credential", "credentials", "encryptedsecret",
            "password", "passwd", "secret", "token",
        }
        or normalized.startswith(("secret", "password", "passwd", "credential", "privatekey"))
        or normalized.endswith(("secret", "password", "passwd", "token", "apikey"))
    )
