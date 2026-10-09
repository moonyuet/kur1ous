"""JSON payload serialisation shared by the ``.krs*`` Python APIs.

Every member's payload crosses into Rust as JSON, and Python's ``json`` module writes
``NaN`` and ``Infinity`` by default — tokens ``serde_json`` refuses. That failure used to
surface as "expected value at line 1 column N" from deep inside the parser rather than
naming the offending field, so it is refused here instead, where the message can say what
is wrong.
"""

from __future__ import annotations

import json
from typing import Any


def payload(data: Any) -> str:
    """Serialise a member payload, refusing values JSON cannot represent."""
    try:
        return json.dumps(data, allow_nan=False)
    except ValueError as exc:
        raise ValueError(
            "payload contains a value JSON cannot represent (NaN or Infinity); check the "
            f"numeric fields: {exc}"
        ) from exc
