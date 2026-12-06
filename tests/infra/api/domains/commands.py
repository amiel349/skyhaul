from tests.infra.api.base import ApiBase
from tests.infra.api.models import Command


class CommandsApi(ApiBase):
    def get(self, command_id: str) -> Command:
        return Command.model_validate(self._get(f"/commands/{command_id}"))
