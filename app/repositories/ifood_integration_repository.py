from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import ASCENDING, ReturnDocument

from app.core.database import MongoDatabase


class IfoodIntegrationRepository:
    def __init__(self, database: MongoDatabase):
        self.attempts = database.get_collection("ifood_authorization_attempts")
        self.authorizations = database.get_collection("ifood_authorizations")
        self.links = database.get_collection("platform_store_links")
        self.attempts.create_index(
            [("expires_at", ASCENDING)], expireAfterSeconds=0,
            name="ttl_ifood_authorization_attempt"
        )
        self.attempts.create_index(
            [("tenant_id", ASCENDING), ("created_at", ASCENDING)],
            name="idx_ifood_attempt_tenant"
        )
        self.authorizations.create_index(
            [("tenant_id", ASCENDING), ("merchant_id", ASCENDING)],
            unique=True, name="uq_ifood_authorization_tenant_merchant"
        )
        self.links.create_index(
            [("tenant_id", ASCENDING), ("platform", ASCENDING),
             ("external_store_id", ASCENDING)],
            unique=True, name="uq_platform_store_link"
        )

    def save_attempt(
        self, tenant_id: str, verifier: str, user_code: str,
        verification_url: str, expires_at: datetime
    ) -> str:
        attempt_id = str(uuid4())
        now = datetime.now(timezone.utc)
        self.attempts.insert_one({
            "_id": attempt_id,
            "tenant_id": tenant_id,
            "authorization_code_verifier": verifier,
            "user_code": user_code,
            "verification_url": verification_url,
            "expires_at": expires_at,
            "created_at": now,
        })
        return attempt_id

    def get_attempt(self, attempt_id: str, tenant_id: str) -> dict | None:
        return self.attempts.find_one({"_id": attempt_id, "tenant_id": tenant_id})

    def delete_attempt(self, attempt_id: str, tenant_id: str) -> None:
        self.attempts.delete_one({"_id": attempt_id, "tenant_id": tenant_id})

    def save_authorization(
        self, tenant_id: str, merchant_id: str, access_token: str,
        refresh_token: str, expires_at: datetime
    ) -> None:
        now = datetime.now(timezone.utc)
        self.authorizations.update_one(
            {"tenant_id": tenant_id, "merchant_id": merchant_id},
            {"$set": {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_at": expires_at,
                "updated_at": now,
                "reauthorization_required": False,
            }, "$unset": {
                "refresh_processing_token": "",
                "refresh_lease_until": "",
            }, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )

    def get_authorization(
        self, tenant_id: str, merchant_id: str
    ) -> dict | None:
        return self.authorizations.find_one({
            "tenant_id": tenant_id, "merchant_id": merchant_id
        })

    def claim_refresh(
        self, tenant_id: str, merchant_id: str, previous_expires_at: datetime,
        lease_seconds: int = 30
    ) -> str | None:
        now = datetime.now(timezone.utc)
        token = str(uuid4())
        document = self.authorizations.find_one_and_update(
            {
                "tenant_id": tenant_id,
                "merchant_id": merchant_id,
                "expires_at": previous_expires_at,
                "$or": [
                    {"refresh_processing_token": {"$exists": False}},
                    {"refresh_lease_until": {"$lte": now}},
                ],
            },
            {"$set": {
                "refresh_processing_token": token,
                "refresh_lease_until": now + timedelta(seconds=lease_seconds),
            }},
            return_document=ReturnDocument.AFTER,
        )
        return token if document else None

    def finish_refresh(
        self, tenant_id: str, merchant_id: str, processing_token: str,
        access_token: str, refresh_token: str, expires_at: datetime
    ) -> bool:
        result = self.authorizations.update_one(
            {
                "tenant_id": tenant_id,
                "merchant_id": merchant_id,
                "refresh_processing_token": processing_token,
            },
            {
                "$set": {
                    "access_token": access_token,
                    "refresh_token": refresh_token,
                    "expires_at": expires_at,
                    "reauthorization_required": False,
                    "updated_at": datetime.now(timezone.utc),
                },
                "$unset": {
                    "refresh_processing_token": "",
                    "refresh_lease_until": "",
                },
            },
        )
        return result.modified_count == 1

    def require_reauthorization(
        self, tenant_id: str, merchant_id: str, processing_token: str
    ) -> None:
        self.authorizations.update_one(
            {
                "tenant_id": tenant_id,
                "merchant_id": merchant_id,
                "refresh_processing_token": processing_token,
            },
            {
                "$set": {"reauthorization_required": True},
                "$unset": {
                    "refresh_processing_token": "",
                    "refresh_lease_until": "",
                },
            },
        )

    def release_refresh(
        self, tenant_id: str, merchant_id: str, processing_token: str
    ) -> None:
        self.authorizations.update_one(
            {
                "tenant_id": tenant_id,
                "merchant_id": merchant_id,
                "refresh_processing_token": processing_token,
            },
            {"$unset": {
                "refresh_processing_token": "",
                "refresh_lease_until": "",
            }},
        )

    def save_link(
        self, tenant_id: str, merchant_id: str, timezone_name: str
    ) -> None:
        now = datetime.now(timezone.utc)
        self.links.update_one(
            {
                "tenant_id": tenant_id,
                "platform": "IFOOD",
                "external_store_id": merchant_id,
            },
            {
                "$set": {
                    "timezone": timezone_name,
                    "enabled": True,
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )

    def get_link(self, tenant_id: str, merchant_id: str) -> dict | None:
        return self.links.find_one({
            "tenant_id": tenant_id,
            "platform": "IFOOD",
            "external_store_id": merchant_id,
            "enabled": True,
        })
