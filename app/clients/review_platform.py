from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from app.models.normalized_review import NormalizedReview


@dataclass(frozen=True)
class PlatformCapabilities:
    list_reviews: bool
    get_review: bool
    publish_reply: bool


@dataclass(frozen=True)
class ReviewPage:
    reviews: list[NormalizedReview]
    next_page: int | str | None


class ReviewPlatform(ABC):
    capabilities: PlatformCapabilities

    @abstractmethod
    def list_reviews(
        self, start: datetime, end: datetime, page: int | str | None = None
    ) -> ReviewPage:
        """List one page within a UTC half-open interval."""

    @abstractmethod
    def get_review(self, review_id: str) -> NormalizedReview:
        """Fetch the current remote review."""

    def publish_reply(self, review_id: str, text: str) -> None:
        raise NotImplementedError("This platform does not support publishing replies")
