from datetime import date, datetime, timezone
from typing import Union
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator


class IfoodAuthorizationStartRequest(BaseModel):
    tenant_id: str = Field(min_length=1)


class IfoodAuthorizationStartResponse(BaseModel):
    attempt_id: str
    user_code: str
    verification_url_complete: str
    expires_in: int
    expires_at: datetime


class IfoodAuthorizationCompleteRequest(BaseModel):
    tenant_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    authorization_code: str = Field(min_length=1)
    merchant_id: UUID | None = None
    timezone: str = "America/Sao_Paulo"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError("Unknown IANA timezone") from error
        return value


class IfoodAuthorizationCompleteResponse(BaseModel):
    tenant_id: str
    merchant_id: UUID | None = None
    authorized: bool
    access_token_expires_at: datetime


class IfoodImportRequest(BaseModel):
    tenant_id: str = Field(min_length=1)
    merchant_id: UUID | None = None
    date_from: Union[datetime, date]
    date_to: Union[datetime, date]
    timezone: str | None = None

    @model_validator(mode="after")
    def valid_order(self):
        if isinstance(self.date_from, datetime) == isinstance(self.date_to, datetime):
            if self.date_from >= self.date_to:
                raise ValueError("date_from must be earlier than date_to")
        return self


class IfoodImportResponse(BaseModel):
    tenant_id: str
    merchant_id: UUID | None = None
    date_from: datetime
    date_to: datetime
    fetched: int
    created: int
    updated: int
    pages: int


class IfoodReplyRequest(BaseModel):
    tenant_id: str = Field(min_length=1)
    merchant_id: UUID
    text: str = Field(min_length=10, max_length=300)


class IfoodReplyResponse(BaseModel):
    review_id: str
    tenant_id: str
    merchant_id: UUID
    status: str
    remote_status: str
    text: str
    attempt_id: str | None = None


class ImportedAnalyzeRequest(BaseModel):
    tenant_id: str = Field(min_length=1)
    merchant_id: UUID
    external_review_id: str | None = None
    quantity: int = Field(default=10, ge=1, le=100)
