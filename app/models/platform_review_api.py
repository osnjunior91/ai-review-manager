from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


ReviewSource = Literal["IFOOD"]


class ReviewOperationRequest(BaseModel):
    source: ReviewSource = "IFOOD"
    tenant_id: str = "default"
    merchant_id: UUID | None = None
    date_from: datetime | date
    date_to: datetime | date
    quantity: int = Field(default=100, ge=1, le=100)
    external_review_id: str | None = None
    authorization_attempt_id: str | None = None
    authorization_code: str | None = None

    @model_validator(mode="after")
    def validate_authorization_pair(self):
        if bool(self.authorization_attempt_id) != bool(self.authorization_code):
            raise ValueError(
                "authorization_attempt_id and authorization_code must be provided together"
            )
        from_is_datetime = isinstance(self.date_from, datetime)
        to_is_datetime = isinstance(self.date_to, datetime)
        if from_is_datetime != to_is_datetime:
            raise ValueError("date_from and date_to must use the same format")
        if self.date_from >= self.date_to:
            raise ValueError("date_from must be earlier than date_to")
        return self


class PlatformReplyRequest(BaseModel):
    source: ReviewSource = "IFOOD"
    tenant_id: str = "default"
    merchant_id: UUID | None = None
    text: str = Field(min_length=10, max_length=300)
    authorization_attempt_id: str | None = None
    authorization_code: str | None = None

    @model_validator(mode="after")
    def validate_authorization_pair(self):
        if bool(self.authorization_attempt_id) != bool(self.authorization_code):
            raise ValueError(
                "authorization_attempt_id and authorization_code must be provided together"
            )
        return self


class AuthorizationRequired(BaseModel):
    action: Literal["AUTHORIZE_STORE"] = "AUTHORIZE_STORE"
    source: ReviewSource
    tenant_id: str
    merchant_id: str
    attempt_id: str
    user_code: str
    verification_url_complete: str
    expires_at: datetime
