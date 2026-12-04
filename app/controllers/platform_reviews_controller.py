from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder

from app.core.config import get_settings
from app.core.dependencies import (
    get_ifood_review_service,
    get_review_processing_service,
    get_review_reply_service,
)
from app.models.platform_review_api import (
    PlatformReplyRequest,
    ReviewOperationRequest,
)
from app.services.ifood_review_service import IfoodReviewService, period_in_utc
from app.services.review_processing_service import ReviewProcessingService
from app.services.review_reply_service import ReviewReplyService


router = APIRouter(prefix="/reviews", tags=["Reviews"])


def _merchant_id(value: UUID | None) -> str:
    settings = get_settings()
    return str(value or settings.ifood_default_merchant_id)


def _tenant_id(value: str | None) -> str:
    return value if value and value != "default" else get_settings().api_default_tenant_id


def _ensure_source_ready(
    service: IfoodReviewService,
    source: Literal["IFOOD"],
    tenant_id: str,
    merchant_id: str,
    attempt_id: str | None,
    authorization_code: str | None,
) -> None:
    link = service.integrations.get_link(tenant_id, merchant_id)
    if link is not None:
        return
    if authorization_code and attempt_id:
        service.oauth.complete(
            tenant_id,
            attempt_id,
            authorization_code,
            merchant_id,
            get_settings().ifood_default_timezone,
        )
        return

    authorization = service.oauth.start(tenant_id)
    raise HTTPException(
        status_code=409,
        detail=jsonable_encoder({
            **authorization,
            "action": "AUTHORIZE_STORE",
            "source": source,
            "tenant_id": tenant_id,
            "merchant_id": merchant_id,
        }),
    )


def _public_review(document: dict[str, Any], analysis: Any = None) -> dict:
    item = dict(document)
    item.pop("_id", None)
    item.pop("reply_token", None)
    item["source"] = item.pop("platform")
    if analysis is not None:
        item["analysis"] = analysis
    return jsonable_encoder(item)


def _parse_date(value: str) -> datetime | date:
    try:
        if "T" in value or " " in value:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.fromisoformat(value)
    except ValueError as error:
        raise HTTPException(422, "Expected ISO date or datetime") from error


@router.get("")
def list_reviews(
    source: Literal["IFOOD"] = "IFOOD",
    tenant_id: str | None = None,
    merchant_id: UUID | None = None,
    date_from: str = Query(...),
    date_to: str = Query(...),
    authorization_attempt_id: Annotated[
        str | None, Header(alias="X-Authorization-Attempt-Id")
    ] = None,
    authorization_code: Annotated[
        str | None, Header(alias="X-Authorization-Code")
    ] = None,
    service: Annotated[
        IfoodReviewService, Depends(get_ifood_review_service)
    ] = None,
):
    if bool(authorization_attempt_id) != bool(authorization_code):
        raise HTTPException(
            422,
            "authorization_attempt_id and authorization_code must be provided together",
        )
    tenant = _tenant_id(tenant_id)
    merchant = _merchant_id(merchant_id)
    _ensure_source_ready(
        service, source, tenant, merchant,
        authorization_attempt_id, authorization_code,
    )
    start_input = _parse_date(date_from)
    end_input = _parse_date(date_to)
    imported = service.import_reviews(
        tenant, merchant, start_input, end_input
    )
    documents = service.sources.list_for_period(
        tenant, source, merchant, imported["date_from"], imported["date_to"]
    )
    return {
        **imported,
        "source": source,
        "items": [_public_review(document) for document in documents],
    }


@router.post("/analyze")
def analyze_reviews(
    request: ReviewOperationRequest,
    service: Annotated[
        IfoodReviewService, Depends(get_ifood_review_service)
    ],
    processing_service: Annotated[
        ReviewProcessingService, Depends(get_review_processing_service)
    ],
):
    tenant = _tenant_id(request.tenant_id)
    merchant = _merchant_id(request.merchant_id)
    _ensure_source_ready(
        service, request.source, tenant, merchant,
        request.authorization_attempt_id, request.authorization_code,
    )
    imported = service.import_reviews(
        tenant, merchant, request.date_from, request.date_to
    )
    result = service.analyze(
        processing_service,
        tenant,
        merchant,
        request.quantity,
        request.external_review_id,
    )
    items = []
    for item in result["items"]:
        analysis = processing_service.repository.find(
            tenant, request.source, item["review_id"], merchant
        )
        payload = dict(item)
        if analysis and analysis.analysis:
            payload["suggested_reply"] = analysis.analysis.suggested_reply
            payload["sentiment"] = analysis.analysis.sentiment
            payload["analysis"] = analysis.analysis.model_dump()
        source = service.sources.find(
            tenant, request.source, merchant, item["review_id"]
        )
        if source:
            payload["review"] = _public_review(source)
        payload["source"] = request.source
        items.append(payload)
    result["items"] = items
    return {**imported, **result, "source": request.source}


@router.post("/{review_id}/reply")
def publish_reply(
    review_id: str,
    request: PlatformReplyRequest,
    reply_service: Annotated[
        ReviewReplyService, Depends(get_review_reply_service)
    ],
    review_service: Annotated[
        IfoodReviewService, Depends(get_ifood_review_service)
    ],
):
    tenant = _tenant_id(request.tenant_id)
    merchant = _merchant_id(request.merchant_id)
    _ensure_source_ready(
        review_service, request.source, tenant, merchant,
        request.authorization_attempt_id, request.authorization_code,
    )
    result = reply_service.publish_ifood(
        tenant,
        merchant,
        review_id,
        request.text,
    )
    result["source"] = request.source
    return result
