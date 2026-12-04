from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException

from app.clients.ifood_review_client import IfoodReviewClient
from app.core.config import Settings
from app.repositories.ifood_integration_repository import (
    IfoodIntegrationRepository,
)
from app.repositories.review_source_repository import ReviewSourceRepository
from app.services.ifood_oauth_service import IfoodOAuthService
from app.services.review_processing_service import ReviewProcessingService


def period_in_utc(
    date_from: datetime | date, date_to: datetime | date, timezone_name: str
) -> tuple[datetime, datetime]:
    zone = ZoneInfo(timezone_name)
    from_is_date = isinstance(date_from, date) and not isinstance(date_from, datetime)
    to_is_date = isinstance(date_to, date) and not isinstance(date_to, datetime)
    if from_is_date != to_is_date:
        raise HTTPException(422, "date_from and date_to must use the same format")
    if from_is_date:
        start = datetime.combine(date_from, time.min, zone)
        end = datetime.combine(date_to + timedelta(days=1), time.min, zone)
    else:
        start = date_from
        end = date_to
        if start.tzinfo is None:
            start = start.replace(tzinfo=zone)
        if end.tzinfo is None:
            end = end.replace(tzinfo=zone)
    if start >= end:
        raise HTTPException(422, "date_from must be earlier than date_to")
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


class IfoodReviewService:
    def __init__(
        self,
        settings: Settings,
        integration_repository: IfoodIntegrationRepository,
        source_repository: ReviewSourceRepository,
        oauth_service: IfoodOAuthService,
        http_client: httpx.Client,
    ):
        self.settings = settings
        self.integrations = integration_repository
        self.sources = source_repository
        self.oauth = oauth_service
        self.http = http_client

    def _link(self, tenant_id: str, merchant_id: str) -> dict:
        if not self.settings.ifood_enabled:
            raise HTTPException(503, "iFood integration is disabled")
        link = self.integrations.get_link(tenant_id, merchant_id)
        if link is None:
            raise HTTPException(
                409, "This merchant is not linked to the tenant after authorization"
            )
        return link

    def _client(self, tenant_id: str, merchant_id: str) -> IfoodReviewClient:
        return IfoodReviewClient(
            tenant_id=tenant_id,
            merchant_id=merchant_id,
            access_token=lambda: self.oauth.access_token(tenant_id, merchant_id),
            client=self.http,
            base_url=self.settings.ifood_base_url,
            page_size=20,
        )

    def import_reviews(
        self, tenant_id: str, merchant_id: str,
        date_from: datetime | date, date_to: datetime | date,
        timezone_name: str | None = None,
    ) -> dict:
        link = self._link(tenant_id, merchant_id)
        start, end = period_in_utc(
            date_from, date_to, timezone_name or link["timezone"]
        )
        client = self._client(tenant_id, merchant_id)
        page: int | str | None = 1
        pages = fetched = created = updated = 0
        try:
            while page is not None:
                envelope = client.list_reviews(start, end, page)
                pages += 1
                for review in envelope.reviews:
                    fetched += 1
                    outcome = self.sources.upsert(review)
                    created += int(outcome == "created")
                    updated += int(outcome == "updated")
                page = envelope.next_page
        except (httpx.HTTPError, ValueError) as error:
            raise HTTPException(502, "Could not import reviews from iFood") from error
        return {
            "tenant_id": tenant_id,
            "merchant_id": merchant_id,
            "date_from": start,
            "date_to": end,
            "fetched": fetched,
            "created": created,
            "updated": updated,
            "pages": pages,
        }

    def analyze(
        self,
        processing_service: ReviewProcessingService,
        tenant_id: str,
        merchant_id: str,
        quantity: int,
        external_review_id: str | None = None,
    ) -> dict:
        self._link(tenant_id, merchant_id)
        if external_review_id:
            source = self.sources.find(
                tenant_id, "IFOOD", merchant_id, external_review_id
            )
            reviews = [source] if source else []
        else:
            reviews = self.sources.list_for_store(
                tenant_id, "IFOOD", merchant_id, quantity
            )

        items = []
        completed = processing = skipped = failed = 0
        for document in reviews[:quantity]:
            comment = document.get("comment")
            if not comment or not comment.strip():
                skipped += 1
                items.append({
                    "review_id": document["external_review_id"],
                    "status": "SKIPPED",
                    "reason": "NO_COMMENT",
                })
                continue
            try:
                result = processing_service.process(
                    tenant_id=tenant_id,
                    platform="IFOOD",
                    external_review_id=document["external_review_id"],
                    external_store_id=merchant_id,
                    review_comment=comment,
                )
                completed += int(result.status == "COMPLETED")
                processing += int(result.status == "PROCESSING")
                items.append({
                    "review_id": document["external_review_id"],
                    "status": result.status,
                    "from_cache": result.from_cache,
                    "sentiment": (
                        result.analysis.sentiment if result.analysis else None
                    ),
                })
            except Exception as error:
                failed += 1
                items.append({
                    "review_id": document["external_review_id"],
                    "status": "FAILED",
                    "error": type(error).__name__,
                })

        return {
            "requested": quantity,
            "available": len(reviews),
            "selected": len(items),
            "completed": completed,
            "processing": processing,
            "skipped": skipped,
            "failed": failed,
            "items": items,
        }
