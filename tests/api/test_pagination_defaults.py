from app.api.schemas import DEFAULT_PAGE_SIZE
from app.main import app

PAGINATED_PATHS = (
    "/api/v1/clients",
    "/api/v1/connections",
    "/api/v1/tools",
    "/api/v1/agents",
    "/api/v1/runs",
    "/api/v1/agents/{agent_id}/runs",
    "/api/v1/audit-events",
)


def test_collection_endpoints_default_to_ten_records():
    paths = app.openapi()["paths"]
    for path in PAGINATED_PATHS:
        parameters = paths[path]["get"]["parameters"]
        limit = next(parameter for parameter in parameters if parameter["name"] == "limit")
        assert limit["schema"]["default"] == DEFAULT_PAGE_SIZE
