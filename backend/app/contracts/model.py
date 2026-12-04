"""Base class for API models.

Fields with defaults are always present in responses, so the response-side JSON schema marks them
required; the generated TypeScript types then need no `?` on fields the server always sends. Request
schemas keep them optional (FastAPI emits separate -Input/-Output schemas when the two differ).
"""

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
