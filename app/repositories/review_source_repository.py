from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import ASCENDING, ReturnDocument

from app.core.database import MongoDatabase
from app.models.normalized_review import NormalizedReview


class ReviewSourceRepository:
    def __init__(self, database: MongoDatabase):
        self.collection = database.get_collection("reviews")
        self.attempts = database.get_collection("review_reply_attempts")
        self.collection.create_index(
            [
                ("tenant_id", ASCENDING),
                ("platform", ASCENDING),
                ("external_store_id", ASCENDING),
                ("external_review_id", ASCENDING),
            ],
            unique=True,
            name="uq_review_source_identity",
        )
        self.collection.create_index(
            [
                ("tenant_id", ASCENDING),
                ("platform", ASCENDING),
                ("external_store_id", ASCENDING),
                ("created_at", ASCENDING),
            ],
            name="idx_review_source_period",
        )

    def upsert(self, review: NormalizedReview) -> str:
        identity = {
            "tenant_id": review.tenant_id,
            "platform": review.platform,
            "external_store_id": review.external_store_id,
            "external_review_id": review.external_review_id,
        }
        content = review.model_dump(mode="python")
        existing = self.collection.find_one(identity)
        comparable = {
            key: existing.get(key)
            for key in content
            if existing is not None
        }
        if existing is not None and comparable == content:
            return "unchanged"

        result = self.collection.update_one(
            identity,
            {
                "$set": {**content, "updated_at": datetime.now(timezone.utc)},
                "$setOnInsert": {
                    "imported_at": datetime.now(timezone.utc),
                    "reply_state": "NOT_STARTED",
                },
            },
            upsert=True,
        )
        return "created" if result.upserted_id is not None else "updated"

    def find(
        self, tenant_id: str, platform: str, external_store_id: str,
        external_review_id: str
    ) -> dict | None:
        return self.collection.find_one({
            "tenant_id": tenant_id,
            "platform": platform,
            "external_store_id": external_store_id,
            "external_review_id": external_review_id,
        })

    def list_for_store(
        self, tenant_id: str, platform: str, external_store_id: str,
        limit: int
    ) -> list[dict]:
        return list(self.collection.find({
            "tenant_id": tenant_id,
            "platform": platform,
            "external_store_id": external_store_id,
        }).sort("created_at", ASCENDING).limit(limit))

    def list_for_period(
        self,
        tenant_id: str,
        platform: str,
        external_store_id: str,
        start: datetime,
        end: datetime,
    ) -> list[dict]:
        return list(self.collection.find({
            "tenant_id": tenant_id,
            "platform": platform,
            "external_store_id": external_store_id,
            "created_at": {"$gte": start, "$lt": end},
        }).sort("created_at", ASCENDING))

    def acquire_reply(
        self, tenant_id: str, platform: str, external_store_id: str,
        external_review_id: str, text: str, lease_seconds: int = 120
    ) -> tuple[str | None, str | None]:
        now = datetime.now(timezone.utc)
        token = str(uuid4())
        attempt_id = str(uuid4())
        document = self.collection.find_one_and_update(
            {
                "tenant_id": tenant_id,
                "platform": platform,
                "external_store_id": external_store_id,
                "external_review_id": external_review_id,
                "$or": [
                    {"reply_state": {"$nin": ["SENDING", "PUBLISHED"]}},
                    {"reply_lease_until": {"$lte": now}},
                ],
            },
            {
                "$set": {
                    "reply_state": "SENDING",
                    "reply_token": token,
                    "reply_attempt_id": attempt_id,
                    "reply_lease_until": now + timedelta(seconds=lease_seconds),
                    "reply_text": text,
                    "reply_updated_at": now,
                },
            },
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            return None, None
        self.attempts.insert_one({
            "_id": attempt_id,
            "tenant_id": tenant_id,
            "platform": platform,
            "external_store_id": external_store_id,
            "external_review_id": external_review_id,
            "text": text,
            "state": "SENDING",
            "created_at": now,
        })
        return token, attempt_id

    def finish_reply(
        self, identity: dict, processing_token: str, state: str,
        attempt_id: str, remote_status: str | None = None,
        error: str | None = None
    ) -> None:
        now = datetime.now(timezone.utc)
        self.collection.update_one(
            {**identity, "reply_token": processing_token},
            {
                "$set": {
                    "reply_state": state,
                    "reply_remote_status": remote_status,
                    "reply_updated_at": now,
                    **({"reply_last_error": error} if error else {}),
                },
                "$unset": {"reply_token": "", "reply_lease_until": ""},
            },
        )
        self.attempts.update_one(
            {"_id": attempt_id},
            {"$set": {
                "state": state,
                "remote_status": remote_status,
                "error": error,
                "completed_at": now,
            }},
        )
