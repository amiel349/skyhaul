from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Id


class CommandApi(ApiBase):
    def get(self, command_id: Id, **options: Any) -> TestResponse:
        return self._get(f"/commands/{command_id}", **options)
