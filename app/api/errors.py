from fastapi import HTTPException


def api_error(status: int, code: str, message: str, details: list | None = None) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, "details": details or []})


def not_found() -> HTTPException:
    return api_error(404, "not_found", "Resource not found")


def conflict(message: str) -> HTTPException:
    return api_error(409, "conflict", message)
