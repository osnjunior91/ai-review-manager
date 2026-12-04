from datetime import datetime, timedelta, timezone
from time import sleep

import httpx
from fastapi import HTTPException

from app.core.config import Settings
from app.core.token_cipher import TokenCipher
from app.repositories.ifood_integration_repository import (
    IfoodIntegrationRepository,
)


def utc_date(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class IfoodOAuthService:
    def __init__(
        self,
        settings: Settings,
        repository: IfoodIntegrationRepository,
        http_client: httpx.Client,
        cipher: TokenCipher,
    ):
        self.settings = settings
        self.repository = repository
        self.client = http_client
        self.cipher = cipher

    def _enabled(self) -> None:
        if not self.settings.ifood_enabled:
            raise HTTPException(503, "iFood integration is disabled")
        if not self.settings.ifood_client_id or not self.settings.ifood_client_secret:
            raise HTTPException(503, "iFood credentials are not configured")

    def _token_url(self) -> str:
        return self.settings.ifood_base_url.rstrip("/") + (
            "/authentication/v1.0/oauth/token"
        )

    def _post_form(self, path: str, data: dict) -> dict:
        try:
            response = self.client.post(
                self.settings.ifood_base_url.rstrip("/") + path,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException as error:
            raise HTTPException(504, "iFood authentication timed out") from error
        except httpx.HTTPStatusError as error:
            if error.response.status_code in (400, 401, 403):
                raise HTTPException(
                    409, "iFood authorization is invalid or has been revoked"
                ) from error
            raise HTTPException(
                502, f"iFood authentication failed with HTTP {error.response.status_code}"
            ) from error
        except (ValueError, httpx.RequestError) as error:
            raise HTTPException(502, "Invalid response from iFood authentication") from error

    def start(self, tenant_id: str) -> dict:
        self._enabled()
        payload = self._post_form(
            "/authentication/v1.0/oauth/userCode",
            {"clientId": self.settings.ifood_client_id},
        )
        required = (
            "userCode", "authorizationCodeVerifier", "verificationUrlComplete",
            "expiresIn",
        )
        if any(field not in payload for field in required):
            raise HTTPException(502, "iFood returned an incomplete authorization code")
        expires_in = int(payload["expiresIn"])
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        attempt_id = self.repository.save_attempt(
            tenant_id=tenant_id,
            verifier=self.cipher.encrypt(str(payload["authorizationCodeVerifier"])),
            user_code=str(payload["userCode"]),
            verification_url=str(payload["verificationUrlComplete"]),
            expires_at=expires_at,
        )
        return {
            "attempt_id": attempt_id,
            "user_code": str(payload["userCode"]),
            "verification_url_complete": str(payload["verificationUrlComplete"]),
            "expires_in": expires_in,
            "expires_at": expires_at,
        }

    def complete(
        self, tenant_id: str, attempt_id: str, authorization_code: str,
        merchant_id: str, timezone_name: str
    ) -> dict:
        self._enabled()
        attempt = self.repository.get_attempt(attempt_id, tenant_id)
        if not attempt:
            raise HTTPException(404, "iFood authorization attempt not found")
        if utc_date(attempt["expires_at"]) <= datetime.now(timezone.utc):
            self.repository.delete_attempt(attempt_id, tenant_id)
            raise HTTPException(410, "iFood authorization attempt expired")

        payload = self._post_form(
            "/authentication/v1.0/oauth/token",
            {
                "grantType": "authorization_code",
                "clientId": self.settings.ifood_client_id,
                "clientSecret": self.settings.ifood_client_secret,
                "authorizationCode": authorization_code,
                "authorizationCodeVerifier": self.cipher.decrypt(
                    attempt["authorization_code_verifier"]
                ),
            },
        )
        access_token, refresh_token, expires_at = self._validated_token(payload)

        try:
            merchant_response = self.client.get(
                self.settings.ifood_base_url.rstrip("/")
                + f"/merchant/v1.0/merchants/{merchant_id}",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            merchant_response.raise_for_status()
        except httpx.TimeoutException as error:
            raise HTTPException(504, "iFood merchant validation timed out") from error
        except httpx.HTTPStatusError as error:
            raise HTTPException(
                409, "The authorization does not provide access to this merchant"
                if error.response.status_code in (401, 403, 404)
                else "Could not validate merchant access with iFood"
            ) from error

        self.repository.save_authorization(
            tenant_id, merchant_id, self.cipher.encrypt(access_token),
            self.cipher.encrypt(refresh_token), expires_at
        )
        self.repository.save_link(tenant_id, merchant_id, timezone_name)
        self.repository.delete_attempt(attempt_id, tenant_id)
        return {
            "tenant_id": tenant_id,
            "merchant_id": merchant_id,
            "authorized": True,
            "access_token_expires_at": expires_at,
        }

    def access_token(self, tenant_id: str, merchant_id: str) -> str:
        authorization = self.repository.get_authorization(tenant_id, merchant_id)
        if not authorization:
            raise HTTPException(409, "The store has not been authorized with iFood")
        if authorization.get("reauthorization_required"):
            raise HTTPException(409, "The store must be authorized with iFood again")
        expires_at = utc_date(authorization["expires_at"])
        margin = timedelta(seconds=self.settings.ifood_token_refresh_margin_seconds)
        if expires_at > datetime.now(timezone.utc) + margin:
            return self.cipher.decrypt(authorization["access_token"])
        return self._refresh(tenant_id, merchant_id, authorization)

    def _refresh(self, tenant_id: str, merchant_id: str, authorization: dict) -> str:
        self._enabled()
        processing_token = self.repository.claim_refresh(
            tenant_id, merchant_id, authorization["expires_at"]
        )
        if processing_token is None:
            for _ in range(5):
                sleep(0.2)
                current = self.repository.get_authorization(tenant_id, merchant_id)
                if current and utc_date(current["expires_at"]) > datetime.now(timezone.utc):
                    return self.cipher.decrypt(current["access_token"])
            raise HTTPException(409, "iFood token refresh is already in progress")

        refresh_token = self.cipher.decrypt(authorization["refresh_token"])
        try:
            payload = self._post_form(
                "/authentication/v1.0/oauth/token",
                {
                    "grantType": "refresh_token",
                    "clientId": self.settings.ifood_client_id,
                    "clientSecret": self.settings.ifood_client_secret,
                    "refreshToken": refresh_token,
                },
            )
            access_token, new_refresh_token, expires_at = self._validated_token(
                payload, refresh_token
            )
            finished = self.repository.finish_refresh(
                tenant_id, merchant_id, processing_token,
                self.cipher.encrypt(access_token),
                self.cipher.encrypt(new_refresh_token),
                expires_at,
            )
            if not finished:
                raise HTTPException(409, "iFood token refresh lease was lost")
            return access_token
        except HTTPException as error:
            if error.status_code == 409:
                self.repository.require_reauthorization(
                    tenant_id, merchant_id, processing_token
                )
            else:
                self.repository.release_refresh(
                    tenant_id, merchant_id, processing_token
                )
            raise

    def _validated_token(
        self, payload: dict, previous_refresh_token: str | None = None
    ) -> tuple[str, str, datetime]:
        access_token = payload.get("accessToken")
        refresh_token = payload.get("refreshToken") or previous_refresh_token
        expires_in = payload.get("expiresIn")
        if not access_token or not refresh_token or not isinstance(expires_in, (int, float)):
            raise HTTPException(502, "iFood returned an incomplete token response")
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
        return str(access_token), str(refresh_token), expires_at
