import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.core.token_cipher import TokenCipher
from app.models.normalized_review import NormalizedReview
from app.services.ifood_oauth_service import IfoodOAuthService
from app.main import app
from app.services.ifood_review_service import IfoodReviewService, period_in_utc
from app.services.review_reply_service import ReviewReplyService


MERCHANT = "00000000-0000-4000-8000-000000000010"
FIXTURE = Path(__file__).parent / "fixtures" / "ifood_reviews_published.json"


def settings():
    return SimpleNamespace(
        ifood_enabled=True,
        ifood_base_url="https://merchant-api.ifood.com.br",
        ifood_client_id="client",
        ifood_client_secret="secret",
        ifood_token_refresh_margin_seconds=300,
    )


def cipher():
    return TokenCipher(Fernet.generate_key().decode())


def normalized_not_replied():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))["reviews"][0]
    payload["status"] = "NOT_REPLIED"
    payload["replies"] = []
    return payload


def test_oauth_authorization_start_and_complete():
    posted = []
    responses = iter([
        {
            "userCode": "ABCD",
            "authorizationCodeVerifier": "verifier-sensitive",
            "verificationUrlComplete": "https://ifood.example/authorize",
            "expiresIn": 600,
        },
        {
            "accessToken": "access-sensitive",
            "refreshToken": "refresh-sensitive",
            "expiresIn": 3600,
        },
    ])

    def handler(request):
        posted.append(request)
        if request.url.path.endswith("/oauth/userCode") or request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json=next(responses))
        return httpx.Response(200, json={"id": MERCHANT})

    repository = Mock()
    token_cipher = cipher()
    repository.save_attempt.return_value = "attempt-1"
    repository.get_attempt.return_value = {
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
        "authorization_code_verifier": token_cipher.encrypt("verifier-sensitive"),
    }
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        service = IfoodOAuthService(settings(), repository, http, token_cipher)
        started = service.start("tenant")
        completed = service.complete(
            "tenant", "attempt-1", "approval-code", MERCHANT,
            "America/Sao_Paulo",
        )

    assert started["user_code"] == "ABCD"
    assert "verification_url_complete" in started
    assert started.get("authorization_code_verifier") is None
    assert completed["authorized"] is True
    assert parse_qs(posted[1].content.decode()) == {
        "grantType": ["authorization_code"],
        "clientId": ["client"],
        "clientSecret": ["secret"],
        "authorizationCode": ["approval-code"],
        "authorizationCodeVerifier": ["verifier-sensitive"],
    }
    repository.save_authorization.assert_called_once()
    saved = repository.save_authorization.call_args.args
    assert saved[2] != "access-sensitive"
    assert saved[3] != "refresh-sensitive"


def test_oauth_refresh_and_reuse_new_refresh_token():
    key_cipher = cipher()
    authorization = {
        "tenant_id": "tenant",
        "merchant_id": MERCHANT,
        "access_token": key_cipher.encrypt("old-access"),
        "refresh_token": key_cipher.encrypt("old-refresh"),
        "expires_at": datetime.now(timezone.utc) - timedelta(seconds=1),
    }
    repository = Mock()
    repository.get_authorization.return_value = authorization
    repository.claim_refresh.return_value = "refresh-lock"
    repository.finish_refresh.return_value = True

    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={
            "accessToken": "new-access",
            "refreshToken": "new-refresh",
            "expiresIn": 7200,
        })

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        token = IfoodOAuthService(
            settings(), repository, http, key_cipher
        ).access_token("tenant", MERCHANT)

    assert token == "new-access"
    assert parse_qs(requests[0].content.decode())["grantType"] == ["refresh_token"]
    saved = repository.finish_refresh.call_args.args
    assert key_cipher.decrypt(saved[3]) == "new-access"
    assert key_cipher.decrypt(saved[4]) == "new-refresh"


def test_revoked_refresh_requires_new_authorization():
    key_cipher = cipher()
    authorization = {
        "access_token": key_cipher.encrypt("old-access"),
        "refresh_token": key_cipher.encrypt("old-refresh"),
        "expires_at": datetime.now(timezone.utc) - timedelta(seconds=1),
    }
    repository = Mock()
    repository.get_authorization.return_value = authorization
    repository.claim_refresh.return_value = "refresh-lock"

    def handler(request):
        return httpx.Response(401, json={"error": "invalid_grant"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(HTTPException) as error:
            IfoodOAuthService(
                settings(), repository, http, key_cipher
            ).access_token("tenant", MERCHANT)

    assert error.value.status_code == 409
    repository.require_reauthorization.assert_called_once_with(
        "tenant", MERCHANT, "refresh-lock"
    )


class MemorySources:
    def __init__(self):
        self.documents = {}
        self.reply_acquisitions = 0
        self.finished = []

    def upsert(self, review):
        key = (review.tenant_id, review.external_store_id, review.external_review_id)
        previous = self.documents.get(key)
        self.documents[key] = review.model_dump()
        if previous is None:
            return "created"
        return "unchanged" if previous == self.documents[key] else "updated"

    def list_for_store(self, tenant_id, platform, merchant_id, limit):
        return [
            value for value in self.documents.values()
            if value["tenant_id"] == tenant_id
            and value["external_store_id"] == merchant_id
        ][:limit]

    def find(self, tenant_id, platform, merchant_id, review_id):
        return self.documents.get((tenant_id, merchant_id, review_id))

    def acquire_reply(self, *args):
        self.reply_acquisitions += 1
        return "publish-lock", "attempt-1"

    def finish_reply(self, *args, **kwargs):
        self.finished.append((args, kwargs))


def review_service(handler):
    integration_repository = Mock()
    integration_repository.get_link.return_value = {
        "timezone": "America/Sao_Paulo",
        "enabled": True,
    }
    source_repository = MemorySources()
    oauth = Mock()
    oauth.access_token.return_value = "token"
    http = httpx.Client(transport=httpx.MockTransport(handler))
    service = IfoodReviewService(
        settings(), integration_repository, source_repository, oauth, http
    )
    return service, source_repository, http


def test_imports_two_published_reviews_and_second_import_is_idempotent():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=payload)

    service, sources, http = review_service(handler)
    try:
        first = service.import_reviews(
            "tenant", MERCHANT,
            datetime(2026, 11, 23, 3, tzinfo=timezone.utc),
            datetime(2026, 11, 24, 2, 59, 59, tzinfo=timezone.utc),
        )
        second = service.import_reviews(
            "tenant", MERCHANT,
            datetime(2026, 11, 23, 3, tzinfo=timezone.utc),
            datetime(2026, 11, 24, 2, 59, 59, tzinfo=timezone.utc),
        )
    finally:
        http.close()

    assert first["fetched"] == 2
    assert first["created"] == 2
    assert second["created"] == second["updated"] == 0
    assert len(sources.documents) == 2
    assert all(r.url.params["addCount"] == "true" for r in seen)


def test_calendar_period_covers_full_store_day_in_utc():
    start, end = period_in_utc(
        date(2026, 11, 23), date(2026, 11, 23), "America/Sao_Paulo"
    )
    assert start == datetime(2026, 11, 23, 3, tzinfo=timezone.utc)
    assert end == datetime(2026, 11, 24, 3, tzinfo=timezone.utc)


def test_import_follows_every_ifood_page():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    seen = []

    def handler(request):
        page = int(request.url.params["page"])
        seen.append(page)
        body = dict(payload)
        body.update({
            "page": page,
            "pageCount": 2,
            "reviews": payload["reviews"][page - 1:page],
            "total": 2,
        })
        return httpx.Response(200, json=body)

    service, sources, http = review_service(handler)
    try:
        result = service.import_reviews(
            "tenant", MERCHANT,
            datetime(2026, 11, 23, 3, tzinfo=timezone.utc),
            datetime(2026, 11, 24, 3, tzinfo=timezone.utc),
        )
    finally:
        http.close()

    assert seen == [1, 2]
    assert result["pages"] == 2
    assert result["fetched"] == 2
    assert len(sources.documents) == 2


def test_imported_reviews_use_existing_ai_pipeline_and_cache_result():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    service, sources, http = review_service(
        lambda request: httpx.Response(200, json=payload)
    )
    service.import_reviews(
        "tenant", MERCHANT,
        datetime(2026, 11, 23, 3, tzinfo=timezone.utc),
        datetime(2026, 11, 24, 3, tzinfo=timezone.utc),
    )
    processing = Mock()
    processing.process.return_value = SimpleNamespace(
        status="COMPLETED", from_cache=True,
        analysis=SimpleNamespace(sentiment="POSITIVE"),
    )
    try:
        result = service.analyze(processing, "tenant", MERCHANT, 10)
    finally:
        http.close()

    assert result["completed"] == 1
    assert result["skipped"] == 1
    call = processing.process.call_args.kwargs
    assert call["external_store_id"] == MERCHANT
    assert call["platform"] == "IFOOD"


def test_published_review_is_blocked_before_reply_lock_or_post():
    remote = json.loads(FIXTURE.read_text(encoding="utf-8"))["reviews"][0]
    posts = 0

    def handler(request):
        nonlocal posts
        if request.method == "POST":
            posts += 1
        return httpx.Response(200, json=remote)

    service, sources, http = review_service(handler)
    normalized = NormalizedReview.model_validate({
        **remote,
        "tenant_id": "tenant",
        "platform": "IFOOD",
        "external_store_id": MERCHANT,
        "external_review_id": remote["id"],
        "created_at": remote["createdAt"],
        "original_status": remote["status"],
    })
    sources.upsert(normalized)
    try:
        with pytest.raises(HTTPException, match="only NOT_REPLIED"):
            ReviewReplyService(service, sources).publish_ifood(
                "tenant", MERCHANT, remote["id"], "Resposta aprovada manualmente"
            )
    finally:
        http.close()

    assert posts == 0
    assert sources.reply_acquisitions == 0


def test_not_replied_review_publishes_approved_text_once():
    remote = normalized_not_replied()
    posts = []

    def handler(request):
        if request.method == "POST":
            posts.append(request)
            return httpx.Response(201)
        return httpx.Response(200, json=remote)

    service, sources, http = review_service(handler)
    key = ("tenant", MERCHANT, remote["id"])
    sources.documents[key] = {
        "tenant_id": "tenant",
        "platform": "IFOOD",
        "external_store_id": MERCHANT,
        "external_review_id": remote["id"],
    }
    try:
        result = ReviewReplyService(service, sources).publish_ifood(
            "tenant", MERCHANT, remote["id"], "Resposta aprovada manualmente"
        )
    finally:
        http.close()

    assert result["status"] == "PUBLISHED"
    assert len(posts) == 1
    assert json.loads(posts[0].content.decode()) == {
        "text": "Resposta aprovada manualmente"
    }
    assert sources.finished[-1][0][2] == "PUBLISHED"


def test_reply_timeout_checks_remote_without_automatic_resend():
    remote = normalized_not_replied()
    posts = 0
    gets = 0

    def handler(request):
        nonlocal posts, gets
        if request.method == "POST":
            posts += 1
            raise httpx.ReadTimeout("timed out", request=request)
        gets += 1
        return httpx.Response(200, json=remote)

    service, sources, http = review_service(handler)
    sources.documents[("tenant", MERCHANT, remote["id"])] = {
        "external_review_id": remote["id"]
    }
    try:
        with pytest.raises(HTTPException) as error:
            ReviewReplyService(service, sources).publish_ifood(
                "tenant", MERCHANT, remote["id"], "Resposta aprovada manualmente"
            )
    finally:
        http.close()

    assert error.value.status_code == 504
    assert posts == 1
    assert gets == 2
    assert sources.finished[-1][0][2] == "TIMEOUT_UNCONFIRMED"


def test_swagger_exposes_ifood_workflow():
    schema = app.openapi()
    assert set(schema["paths"]) == {
        "/reviews",
        "/reviews/analyze",
        "/reviews/{review_id}/reply",
    }


def test_first_list_call_starts_authorization_automatically(monkeypatch):
    from app.controllers.platform_reviews_controller import list_reviews

    service = Mock()
    service.integrations.get_link.return_value = None
    service.oauth.start.return_value = {
        "attempt_id": "attempt-1",
        "user_code": "ABCD",
        "verification_url_complete": "https://portal.ifood/authorize",
        "expires_in": 600,
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    monkeypatch.setattr(
        "app.controllers.platform_reviews_controller.get_settings",
        lambda: SimpleNamespace(
            ifood_default_merchant_id=MERCHANT,
            ifood_default_timezone="America/Sao_Paulo",
            api_default_tenant_id="default",
        ),
    )

    with pytest.raises(HTTPException) as error:
        list_reviews(
            date_from="2026-11-23",
            date_to="2026-11-23",
            service=service,
        )

    assert error.value.status_code == 409
    assert error.value.detail["action"] == "AUTHORIZE_STORE"
    assert error.value.detail["attempt_id"] == "attempt-1"
    assert isinstance(error.value.detail["expires_at"], str)
    service.oauth.start.assert_called_once_with("default")


def test_authorization_required_returns_json_not_500(monkeypatch):
    from app.core.dependencies import get_ifood_review_service
    from fastapi.testclient import TestClient

    service = Mock()
    service.integrations.get_link.return_value = None
    service.oauth.start.return_value = {
        "attempt_id": "attempt-json",
        "user_code": "ABCD",
        "verification_url_complete": "https://portal.ifood/authorize",
        "expires_in": 600,
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    app.dependency_overrides[get_ifood_review_service] = lambda: service
    try:
        response = TestClient(app).get(
            "/reviews",
            params={
                "date_from": "2026-11-23",
                "date_to": "2026-11-23",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert response.json()["detail"]["action"] == "AUTHORIZE_STORE"
    assert isinstance(response.json()["detail"]["expires_at"], str)


def test_same_list_call_completes_authorization_and_fetches(monkeypatch):
    from app.controllers.platform_reviews_controller import list_reviews

    service = Mock()
    service.integrations.get_link.return_value = None
    service.oauth.complete.return_value = {"authorized": True}
    service.import_reviews.return_value = {
        "date_from": datetime(2026, 11, 23, tzinfo=timezone.utc),
        "date_to": datetime(2026, 11, 24, tzinfo=timezone.utc),
        "fetched": 0,
        "created": 0,
        "updated": 0,
        "pages": 1,
    }
    service.sources.list_for_period.return_value = []
    monkeypatch.setattr(
        "app.controllers.platform_reviews_controller.get_settings",
        lambda: SimpleNamespace(
            ifood_default_merchant_id=MERCHANT,
            ifood_default_timezone="America/Sao_Paulo",
            api_default_tenant_id="default",
        ),
    )

    result = list_reviews(
        date_from="2026-11-23",
        date_to="2026-11-23",
        authorization_attempt_id="attempt-1",
        authorization_code="authorization-code",
        service=service,
    )

    assert result["fetched"] == 0
    service.oauth.complete.assert_called_once_with(
        "default", "attempt-1", "authorization-code", MERCHANT,
        "America/Sao_Paulo",
    )
    service.import_reviews.assert_called_once()
