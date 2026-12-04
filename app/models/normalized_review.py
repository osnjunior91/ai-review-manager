from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator


class NormalizedReply(BaseModel):
    text: str
    created_at: datetime | None = None
    author: str | None = None

    @field_validator("created_at")
    @classmethod
    def normalize_date(cls, value: datetime | None) -> datetime | None:
        if value is not None:
            if value.utcoffset() is None:
                raise ValueError("Reply timestamp must include a timezone")
            return value.astimezone(timezone.utc)
        return value


class NormalizedReview(BaseModel):
    tenant_id: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    external_store_id: str = Field(min_length=1)
    external_review_id: str = Field(min_length=1)
    score: float
    comment: str | None = None
    created_at: datetime
    original_status: str
    visibility: str | None = None
    replies: list[NormalizedReply] = Field(default_factory=list)
    order_number: str | None = None

    @field_validator("created_at")
    @classmethod
    def normalize_date(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("Review timestamp must include a timezone")
        return value.astimezone(timezone.utc)
