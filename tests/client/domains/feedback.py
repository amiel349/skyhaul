from collections.abc import Mapping

from tests.client.base import ApiBase
from tests.client.models import Feedback, FeedbackPage
from tests.client.response import ApiResponse, NoContent
from tests.client.routes import DELETE_FEEDBACK, LIST_FEEDBACK, SEND_FEEDBACK


class FeedbackApi(ApiBase):
    def send(self, body: Mapping[str, object]) -> ApiResponse[Feedback]:
        """``rating``, ``message`` or both, and optionally the ``context`` the app was in."""
        return self._call(SEND_FEEDBACK, Feedback, body=body)

    def list(self) -> ApiResponse[FeedbackPage]:
        """The newest page (admin only)."""
        return self._call(LIST_FEEDBACK, FeedbackPage, query={"limit": 200})

    def delete(self, feedback_id: str) -> ApiResponse[NoContent]:
        return self._call(DELETE_FEEDBACK, NoContent, feedback_id=feedback_id)
