from datetime import datetime, timezone
from typing import Callable
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

from app.clients.review_platform import PlatformCapabilities, ReviewPage, ReviewPlatform
from app.models.normalized_review import NormalizedReply, NormalizedReview


class IfoodReply(BaseModel):
    text: str
    createdAt: datetime | None = None
    from_: str | None = Field(default=None, alias="from")


class IfoodMerchant(BaseModel):
    id: str


class IfoodOrder(BaseModel):
    shortId: str | None = None


class IfoodReview(BaseModel):
    id: str
    score: float
    status: str
    comment: str | None = None
    replies: list[IfoodReply] = Field(default_factory=list)
    createdAt: datetime
    merchant: IfoodMerchant
    order: IfoodOrder | None = None
    visibility: str | None = None


class IfoodPage(BaseModel):
    page: int = Field(ge=1)
    size: int = Field(ge=1)
    reviews: list[IfoodReview]
    total: int = Field(ge=0)
    pageCount: int = Field(ge=0)


class IfoodReviewClient(ReviewPlatform):
    capabilities = PlatformCapabilities(True, True, True)

    def __init__(
        self,
        tenant_id: str,
        merchant_id: str,
        access_token: Callable[[], str],
        client: httpx.Client,
        page_size: int = 20,
        base_url: str = "https://merchant-api.ifood.com.br",
    ):
        self.tenant_id = tenant_id
        self.merchant_id = merchant_id
        self.access_token = access_token
        self.client = client
        self.page_size = page_size
        self.base_url = base_url.rstrip("/")
        self.path = (
            self.base_url + "/review/v2.0/merchants/"
            + quote(merchant_id, safe="") + "/reviews"
        )

    def _normalize(self, review: IfoodReview) -> NormalizedReview:
        if review.merchant.id != self.merchant_id:
            raise ValueError("iFood returned a review for another merchant")
        return NormalizedReview(
            tenant_id=self.tenant_id,
            platform="IFOOD",
            external_store_id=review.merchant.id,
            external_review_id=review.id,
            score=review.score,
            comment=review.comment,
            created_at=review.createdAt,
            original_status=review.status,
            visibility=review.visibility,
            order_number=review.order.shortId if review.order else None,
            replies=[
                NormalizedReply(text=r.text, created_at=r.createdAt, author=r.from_)
                for r in review.replies
            ],
        )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token()}"}

    def list_reviews(
        self, start: datetime, end: datetime, page: int | str | None = None
    ) -> ReviewPage:
        if start.utcoffset() is None or end.utcoffset() is None or start >= end:
            raise ValueError("Expected a timezone-aware, nonempty interval")
        if page is not None and (not isinstance(page, int) or isinstance(page, bool) or page < 1):
            raise ValueError("iFood requires a positive page number")
        current_page = page or 1
        response = self.client.get(
            self.path,
            headers=self._headers(),
            params={
                "page": current_page,
                "pageSize": self.page_size,
                "addCount": "true",
                "dateFrom": start.astimezone(timezone.utc).isoformat().replace(
                    "+00:00", "Z"
                ),
                "dateTo": end.astimezone(timezone.utc).isoformat().replace(
                    "+00:00", "Z"
                ),
            },
        )
        response.raise_for_status()
        envelope = IfoodPage.model_validate(response.json())
        if envelope.page != current_page:
            raise ValueError("iFood returned an unexpected page")
        return ReviewPage(
            [self._normalize(review) for review in envelope.reviews],
            current_page + 1 if current_page < envelope.pageCount else None,
        )

    def get_review(self, review_id: str) -> NormalizedReview:
        response = self.client.get(
            self.path + "/" + quote(review_id, safe=""), headers=self._headers()
        )
        response.raise_for_status()
        review = self._normalize(IfoodReview.model_validate(response.json()))
        if review.external_review_id != review_id:
            raise ValueError("iFood returned an unexpected review")
        return review

    def publish_reply(self, review_id: str, text: str) -> None:
        response = self.client.post(
            self.path + "/" + quote(review_id, safe="") + "/answers",
            headers=self._headers(),
            json={"text": text},
        )
        response.raise_for_status()

    @staticmethod
    def ensure_reply_allowed(review: NormalizedReview, text: str) -> None:
        if not 10 <= len(text.strip()) <= 300:
            raise ValueError("Reply text must contain 10 to 300 characters")
        if review.original_status != "NOT_REPLIED":
            raise ValueError(
                f"Review is {review.original_status}; "
                "only NOT_REPLIED can be answered"
            )
