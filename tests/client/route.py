"""A route of the API, as the OpenAPI spec names it. ``tests/client/routes.py`` holds them all."""

from __future__ import annotations

import re
from typing import NamedTuple
from urllib.parse import quote

_PARAMETER = re.compile(r"\{(\w+)\}")


class Route(NamedTuple):
    method: str
    base: str
    path: str
    operation_id: str

    def target(self, **params: str) -> str:
        """The request path: the base and the path with each ``{name}`` filled in and quoted."""
        names = set(_PARAMETER.findall(self.path))
        if names != set(params):
            raise ValueError(f"{self.operation_id} takes {sorted(names)}, got {sorted(params)}")
        return self.base + _PARAMETER.sub(lambda m: quote(params[m.group(1)], safe=""), self.path)
