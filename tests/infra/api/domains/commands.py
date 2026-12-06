from tests.infra.api.base import ApiBase
from tests.infra.api.models import Command


class CommandsApi(ApiBase):
    def get(self, command_id: str) -> Command:
        return Command.model_validate(self._get(f"/commands/{command_id}"))

    def read_log(self) -> None:
        """The fleet-wide command log, which only an admin may read. Returns only when the
        server allowed it; a refusal raises ``ApiError``."""
        self._get("/commands?limit=1")
