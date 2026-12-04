import httpx
from fastapi import HTTPException

from app.clients.ifood_review_client import IfoodReviewClient
from app.repositories.review_source_repository import ReviewSourceRepository
from app.services.ifood_review_service import IfoodReviewService


class ReviewReplyService:
    def __init__(
        self,
        ifood_service: IfoodReviewService,
        source_repository: ReviewSourceRepository,
    ):
        self.ifood = ifood_service
        self.sources = source_repository

    def publish_ifood(
        self, tenant_id: str, merchant_id: str, review_id: str, text: str
    ) -> dict:
        text = text.strip()
        self.ifood._link(tenant_id, merchant_id)
        local = self.sources.find(tenant_id, "IFOOD", merchant_id, review_id)
        if local is None:
            raise HTTPException(409, "Review must be imported before publishing")

        client: IfoodReviewClient = self.ifood._client(tenant_id, merchant_id)
        try:
            remote = client.get_review(review_id)
        except (httpx.HTTPError, ValueError) as error:
            raise HTTPException(502, "Could not verify the review with iFood") from error
        try:
            client.ensure_reply_allowed(remote, text)
        except ValueError as error:
            detail = str(error)
            raise HTTPException(
                422 if "characters" in detail else 409, detail
            ) from error

        token, attempt_id = self.sources.acquire_reply(
            tenant_id, "IFOOD", merchant_id, review_id, text
        )
        if token is None or attempt_id is None:
            raise HTTPException(409, "A reply operation is already in progress")
        identity = {
            "tenant_id": tenant_id,
            "platform": "IFOOD",
            "external_store_id": merchant_id,
            "external_review_id": review_id,
        }
        try:
            client.publish_reply(review_id, text)
        except httpx.TimeoutException as error:
            reconciliation_detail = ""
            try:
                current = client.get_review(review_id)
                if current.original_status != "NOT_REPLIED" or current.replies:
                    self.sources.finish_reply(
                        identity, token, "PUBLISHED", attempt_id,
                        current.original_status
                    )
                    return self._response(
                        tenant_id, merchant_id, review_id, text, attempt_id,
                        "PUBLISHED", current.original_status
                    )
            except (httpx.HTTPError, ValueError) as reconciliation_error:
                reconciliation_detail = f" ({type(reconciliation_error).__name__})"
            self.sources.finish_reply(
                identity, token, "TIMEOUT_UNCONFIRMED", attempt_id,
                "UNKNOWN",
                "Timeout while publishing; remote state is not confirmed"
                + reconciliation_detail,
            )
            raise HTTPException(
                504,
                "iFood timed out; the reply was not automatically retried",
            ) from error
        except httpx.HTTPStatusError as error:
            self.sources.finish_reply(
                identity, token, "FAILED", attempt_id, remote.original_status,
                f"iFood returned HTTP {error.response.status_code}"
            )
            raise HTTPException(
                502, f"iFood rejected the reply with HTTP {error.response.status_code}"
            ) from error
        except httpx.RequestError as error:
            self.sources.finish_reply(
                identity, token, "FAILED", attempt_id, remote.original_status,
                f"iFood connection failed: {type(error).__name__}",
            )
            raise HTTPException(
                502, "Could not connect to iFood while publishing the reply"
            ) from error

        self.sources.finish_reply(
            identity, token, "PUBLISHED", attempt_id, "PUBLISHED"
        )
        return self._response(
            tenant_id, merchant_id, review_id, text, attempt_id,
            "PUBLISHED", "PUBLISHED"
        )

    @staticmethod
    def _response(
        tenant_id: str, merchant_id: str, review_id: str, text: str,
        attempt_id: str, state: str, remote_status: str
    ) -> dict:
        return {
            "review_id": review_id,
            "tenant_id": tenant_id,
            "merchant_id": merchant_id,
            "status": state,
            "remote_status": remote_status,
            "text": text,
            "attempt_id": attempt_id,
        }
