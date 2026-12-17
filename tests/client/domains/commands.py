from tests.client.base import ApiBase
from tests.client.models import Command
from tests.client.routes import GET_COMMAND


class CommandsApi(ApiBase):
    def get(self, command_id: str) -> Command:
        return Command.model_validate(self._get(GET_COMMAND, command_id=command_id))
