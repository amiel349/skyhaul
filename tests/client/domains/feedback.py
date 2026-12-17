from tests.client.base import ApiBase
from tests.client.models import Feedback
from tests.client.routes import LIST_FEEDBACK


class FeedbackApi(ApiBase):
    def matching(self, text: str) -> tuple[Feedback, ...]:
        """The newest page of feedback (admin only), narrowed to the messages that contain
        ``text``: a test passes its own unique marker."""
        page = self._get(LIST_FEEDBACK, query={"limit": 200})
        items = (Feedback.model_validate(item) for item in page["items"])
        return tuple(item for item in items if item.message and text in item.message)
