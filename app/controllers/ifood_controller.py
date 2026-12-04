from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.dependencies import (
    get_ifood_oauth_service,
    get_ifood_review_service,
    get_review_processing_service,
    get_review_reply_service,
)
from app.core.config import get_settings
from app.models.ifood_models import (
    IfoodAuthorizationCompleteRequest,
    IfoodAuthorizationCompleteResponse,
    IfoodAuthorizationStartRequest,
    IfoodAuthorizationStartResponse,
    IfoodImportRequest,
    IfoodImportResponse,
    IfoodReplyRequest,
    IfoodReplyResponse,
    ImportedAnalyzeRequest,
)
from app.services.ifood_oauth_service import IfoodOAuthService
from app.services.ifood_review_service import IfoodReviewService
from app.services.review_processing_service import ReviewProcessingService
from app.services.review_reply_service import ReviewReplyService


router = APIRouter(prefix="/reviews/ifood", tags=["iFood Review"])


@router.post("/oauth/start", response_model=IfoodAuthorizationStartResponse)
def start_authorization(
    request: IfoodAuthorizationStartRequest,
    service: Annotated[IfoodOAuthService, Depends(get_ifood_oauth_service)],
):
    return service.start(request.tenant_id)


@router.post(
    "/oauth/complete", response_model=IfoodAuthorizationCompleteResponse
)
def complete_authorization(
    request: IfoodAuthorizationCompleteRequest,
    service: Annotated[IfoodOAuthService, Depends(get_ifood_oauth_service)],
):
    merchant_id = request.merchant_id or get_settings().ifood_default_merchant_id
    return service.complete(
        tenant_id=request.tenant_id,
        attempt_id=request.attempt_id,
        authorization_code=request.authorization_code,
        merchant_id=str(merchant_id),
        timezone_name=request.timezone,
    )


@router.post("/import", response_model=IfoodImportResponse)
def import_reviews(
    request: IfoodImportRequest,
    service: Annotated[IfoodReviewService, Depends(get_ifood_review_service)],
):
    merchant_id = request.merchant_id or get_settings().ifood_default_merchant_id
    return service.import_reviews(
        tenant_id=request.tenant_id,
        merchant_id=str(merchant_id),
        date_from=request.date_from,
        date_to=request.date_to,
        timezone_name=request.timezone,
    )


@router.post("/analyze")
def analyze_imported_reviews(
    request: ImportedAnalyzeRequest,
    service: Annotated[IfoodReviewService, Depends(get_ifood_review_service)],
    processing_service: Annotated[
        ReviewProcessingService, Depends(get_review_processing_service)
    ],
):
    merchant_id = request.merchant_id or get_settings().ifood_default_merchant_id
    return service.analyze(
        processing_service=processing_service,
        tenant_id=request.tenant_id,
        merchant_id=str(merchant_id),
        quantity=request.quantity,
        external_review_id=request.external_review_id,
    )


@router.post("/{review_id}/reply", response_model=IfoodReplyResponse)
def publish_reply(
    review_id: str,
    request: IfoodReplyRequest,
    service: Annotated[ReviewReplyService, Depends(get_review_reply_service)],
):
    merchant_id = request.merchant_id or get_settings().ifood_default_merchant_id
    return service.publish_ifood(
        tenant_id=request.tenant_id,
        merchant_id=str(merchant_id),
        review_id=review_id,
        text=request.text,
    )
