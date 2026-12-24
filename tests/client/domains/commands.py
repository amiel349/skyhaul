from tests.client.base import ApiBase
from tests.client.models import Command
from tests.client.response import ApiResponse
from tests.client.routes import GET_COMMAND


class CommandsApi(ApiBase):
    def get(self, command_id: str) -> ApiResponse[Command]:
        return self._call(GET_COMMAND, Command, command_id=command_id)
