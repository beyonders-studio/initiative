"""What the API answers a refusal with, for a test to compare a response to."""

import json
from typing import Any

from app.core.errors import CodedError, problem


def refusal_body(refusal: CodedError) -> dict[str, Any]:
    return json.loads(
        problem(refusal.status_code, refusal.code, params=refusal.params).body
    )
