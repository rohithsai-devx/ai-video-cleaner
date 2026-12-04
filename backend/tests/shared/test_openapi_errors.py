"""The OpenAPI spec types every failure as the `{ code, message }` envelope."""


def test_spec_types_every_error_as_api_error() -> None:
    from app.main import create_app

    spec = create_app(manage_pool=False).openapi()
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    for path, item in spec["paths"].items():
        for method, op in item.items():
            assert "default" in op["responses"], f"{method} {path}"
