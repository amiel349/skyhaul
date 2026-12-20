from collections.abc import Mapping

from tests.client.base import ApiBase
from tests.client.models import Feedback
from tests.client.routes import DELETE_FEEDBACK, LIST_FEEDBACK, SEND_FEEDBACK


class FeedbackApi(ApiBase):
    def send(
        self,
        *,
        rating: int | None = None,
        message: str | None = None,
        context: Mapping[str, str] | None = None,
        body: Mapping[str, object] | None = None,
    ) -> Feedback:
        """A rating, a message or both, with where the app was. Only what is given is sent, so
        a ``None`` argument is left out; an explicit ``null`` goes through ``body``, which is
        merged over the rest: a validation test's invalid field (``{"rating": 6}``)."""
        given: dict[str, object] = {"rating": rating, "message": message, "context": context}
        sent = {name: value for name, value in given.items() if value is not None}
        sent.update(body or {})
        return Feedback.model_validate(self._post(SEND_FEEDBACK, sent, expect=201))

    def matching(self, text: str) -> tuple[Feedback, ...]:
        """The newest page of feedback (admin only), narrowed to the messages that contain
        ``text``: a test passes its own unique marker."""
        page = self._get(LIST_FEEDBACK, query={"limit": 200})
        items = (Feedback.model_validate(item) for item in page["items"])
        return tuple(item for item in items if item.message and text in item.message)

    def delete(self, feedback_id: str) -> None:
        """Admin only; 404 once it is gone."""
        self._delete(DELETE_FEEDBACK, feedback_id=feedback_id)
