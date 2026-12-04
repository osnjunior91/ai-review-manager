import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.clients.ifood_review_client import IfoodReviewClient


MERCHANT = "00000000-0000-4000-8000-000000000010"
FIXTURE = Path(__file__).parent / "fixtures" / "ifood_reviews_published.json"


def test_list_normalizes_published_reviews_and_sends_dates():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler), timeout=5) as http:
        client = IfoodReviewClient("tenant", MERCHANT, lambda: "token", http)
        page = client.list_reviews(
            datetime(2026, 11, 23, 3, tzinfo=timezone.utc),
            datetime(2026, 11, 24, 3, tzinfo=timezone.utc),
        )

    assert len(page.reviews) == 2
    assert page.next_page is None
    assert [r.original_status for r in page.reviews] == ["PUBLISHED", "PUBLISHED"]
    assert page.reviews[1].comment is None
    assert page.reviews[1].replies[0].author == "MERCHANT"
    assert page.reviews[0].order_number == "1001"
    params = requests[0].url.params
    assert params["page"] == "1"
    assert params["pageSize"] == "20"
    assert params["addCount"] == "true"
    assert params["dateFrom"] == "2026-11-23T03:00:00Z"
    assert params["dateTo"] == "2026-11-24T03:00:00Z"


def test_pagination_and_store_mismatch():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["pageCount"] = 2

    def handler(request):
        payload["page"] = int(request.url.params["page"])
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = IfoodReviewClient("tenant", MERCHANT, lambda: "token", http)
        start = datetime(2026, 11, 23, tzinfo=timezone.utc)
        end = datetime(2026, 11, 24, tzinfo=timezone.utc)
        assert client.list_reviews(start, end).next_page == 2
        assert client.list_reviews(start, end, 2).next_page is None
        payload["reviews"][0]["merchant"]["id"] = "other"
        with pytest.raises(ValueError, match="another merchant"):
            client.list_reviews(start, end)
