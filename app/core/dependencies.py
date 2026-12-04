
from typing import Generator

from fastapi import Depends, HTTPException

from app.core.database import MongoDatabase
from app.repositories.review_analysis_repository import (
    ReviewAnalysisRepository,
)
from app.services.ai_analysis_service import AIAnalysisService
from app.services.review_processing_service import (
    ReviewProcessingService,
)
from app.services.review_batch_service import (
    ReviewBatchService,
)
from app.services.review_query_service import ReviewQueryService
from app.services.review_statistics_service import ReviewStatisticsService
from app.core.config import get_settings
from app.core.token_cipher import TokenCipher
from app.repositories.ifood_integration_repository import IfoodIntegrationRepository
from app.repositories.review_source_repository import ReviewSourceRepository
from app.services.ifood_oauth_service import IfoodOAuthService
from app.services.ifood_review_service import IfoodReviewService
from app.services.review_reply_service import ReviewReplyService
import httpx


def get_review_processing_service() -> Generator[
    ReviewProcessingService, None, None
]:
    database = MongoDatabase()

    try:
        repository = ReviewAnalysisRepository(database)
        ai_service = AIAnalysisService()

        yield ReviewProcessingService(
            repository=repository,
            ai_service=ai_service
        )

    finally:
        database.close()


def get_review_batch_service(
    processing_service: ReviewProcessingService = Depends(
        get_review_processing_service
    )
) -> ReviewBatchService:

    return ReviewBatchService(
        repository=processing_service.repository,
        processing_service=processing_service
    )


def get_review_repository() -> Generator[
    ReviewAnalysisRepository, None, None
]:
    database = MongoDatabase()
    try:
        yield ReviewAnalysisRepository(database)
    finally:
        database.close()


def get_review_query_service(
    repository: ReviewAnalysisRepository = Depends(get_review_repository)
) -> ReviewQueryService:
    return ReviewQueryService(repository)


def get_review_statistics_service(
    repository: ReviewAnalysisRepository = Depends(get_review_repository)
) -> ReviewStatisticsService:
    return ReviewStatisticsService(repository)


def get_ifood_oauth_service() -> Generator[IfoodOAuthService, None, None]:
    settings = get_settings()
    if not settings.ifood_enabled:
        raise HTTPException(status_code=503, detail="iFood integration is disabled")
    try:
        cipher = TokenCipher(settings.ifood_token_encryption_key)
    except ValueError as error:
        raise HTTPException(
            status_code=503,
            detail="IFOOD_TOKEN_ENCRYPTION_KEY is not configured correctly",
        ) from error
    database = MongoDatabase()
    timeout = httpx.Timeout(settings.ifood_request_timeout_seconds)
    with httpx.Client(timeout=timeout) as client:
        try:
            yield IfoodOAuthService(
                settings=settings,
                repository=IfoodIntegrationRepository(database),
                http_client=client,
                cipher=cipher,
            )
        finally:
            database.close()


def get_ifood_review_service(
    oauth_service: IfoodOAuthService = Depends(get_ifood_oauth_service)
) -> Generator[IfoodReviewService, None, None]:
    settings = get_settings()
    database = MongoDatabase()
    with httpx.Client(
        timeout=httpx.Timeout(settings.ifood_request_timeout_seconds)
    ) as client:
        try:
            yield IfoodReviewService(
                settings=settings,
                integration_repository=IfoodIntegrationRepository(database),
                source_repository=ReviewSourceRepository(database),
                oauth_service=oauth_service,
                http_client=client,
            )
        finally:
            database.close()


def get_review_reply_service(
    review_service: IfoodReviewService = Depends(get_ifood_review_service)
) -> ReviewReplyService:
    return ReviewReplyService(review_service, review_service.sources)
