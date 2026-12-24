from collections.abc import Mapping
from typing import Any

from tests.client.answer import Request
from tests.client.base import ApiBase, nothing, operation
from tests.client.models import Feedback
from tests.client.routes import DELETE_FEEDBACK, LIST_FEEDBACK, SEND_FEEDBACK


class FeedbackApi(ApiBase):
    @operation
    def send(
        self,
        *,
        rating: int | None = None,
        message: str | None = None,
        context: Mapping[str, str] | None = None,
        body: Mapping[str, object] | None = None,
    ) -> Request[Feedback]:
        """A rating, a message or both, with where the app was. Only what is given is sent, so
        a ``None`` argument is left out; an explicit ``null`` goes through ``body``, which is
        merged over the rest: a validation test's invalid field (``{"rating": 6}``)."""
        given: dict[str, object] = {"rating": rating, "message": message, "context": context}
        sent = {name: value for name, value in given.items() if value is not None}
        sent.update(body or {})
        return Request(SEND_FEEDBACK, Feedback.model_validate, frozenset({201}), body=sent)

    @operation
    def matching(self, text: str) -> Request[tuple[Feedback, ...]]:
        """The newest page of feedback (admin only), narrowed to the messages that contain
        ``text``: a test passes its own unique marker."""

        def read(page: Any) -> tuple[Feedback, ...]:
            items = (Feedback.model_validate(item) for item in page["items"])
            return tuple(item for item in items if item.message and text in item.message)

        return Request(LIST_FEEDBACK, read, query={"limit": 200})

    @operation
    def delete(self, feedback_id: str) -> Request[None]:
        """Admin only; 404 once it is gone."""
        return Request(
            DELETE_FEEDBACK, nothing, frozenset({204}), params={"feedback_id": feedback_id}
        )
