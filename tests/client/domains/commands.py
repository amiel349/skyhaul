from tests.client.answer import Request
from tests.client.base import ApiBase, operation
from tests.client.models import Command
from tests.client.routes import GET_COMMAND


class CommandsApi(ApiBase):
    @operation
    def get(self, command_id: str) -> Request[Command]:
        return Request(GET_COMMAND, Command.model_validate, params={"command_id": command_id})
