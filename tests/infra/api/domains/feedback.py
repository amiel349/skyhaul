from tests.infra.api.base import ApiBase
from tests.infra.api.models import Feedback


class FeedbackApi(ApiBase):
    def matching(self, text: str) -> tuple[Feedback, ...]:
        """The newest page of feedback (admin only), narrowed to the messages that contain
        ``text``: a test passes its own unique marker."""
        page = self._get("/feedback?limit=200")
        items = (Feedback.model_validate(item) for item in page["items"])
        return tuple(item for item in items if item.message and text in item.message)
