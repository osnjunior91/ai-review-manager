from datetime import datetime, timezone
from unittest.mock import Mock

from bson import ObjectId
from fastapi.testclient import TestClient

from app.main import app
from app.core.dependencies import (
    get_ifood_review_service,
    get_review_processing_service,
)
from app.repositories.review_analysis_repository import ReviewAnalysisRepository
from app.services.review_query_service import ReviewQueryService
from app.services.review_statistics_service import ReviewStatisticsService


class RepositoryStub:
    pass


def test_invalid_object_id():
    service = ReviewQueryService(Mock())
    from fastapi import HTTPException

    try:
        service.get_analysis("invalid", None)
    except HTTPException as error:
        assert error.status_code == 400
    else:
        raise AssertionError("Expected HTTP 400")


def test_analysis_not_found():
    repository = Mock()
    repository.find_by_id.return_value = None
    service = ReviewQueryService(repository)
    from fastapi import HTTPException

    try:
        service.get_analysis(str(ObjectId()), "loja-001")
    except HTTPException as error:
        assert error.status_code == 404
    else:
        raise AssertionError("Expected HTTP 404")


def test_paginated_list_response():
    now = datetime.now(timezone.utc)
    oid = ObjectId()
    repository = Mock()
    repository.list_analyses.return_value = (
        [{"_id": oid, "tenant_id": "loja", "platform": "IFOOD",
          "external_review_id": "1", "status": "COMPLETED",
          "created_at": now, "updated_at": now,
          "processing_token": "secret"}],
        21,
    )
    service = ReviewQueryService(repository)
    result = service.list_analyses(
        2, 10, None, None, None, None, None, None, None, None
    )
    assert result["page"] == 2
    assert result["page_count"] == 3
    assert result["items"][0]["id"] == str(oid)
    assert "processing_token" not in result["items"][0]


def test_statistics_mixed_values():
    repository = Mock()
    repository.get_statistics.return_value = {
        "totals": [{"total": 4, "completed": 3, "processing": 1, "failed": 0}],
        "sentiments": [
            {"_id": "POSITIVE", "count": 1},
            {"_id": "NEGATIVE", "count": 1},
            {"_id": "MIXED", "count": 1},
        ],
        "severities": [{"_id": "HIGH", "count": 1}],
        "metrics": [{"average": 7.333, "requires_attention": 1,
                     "valid_count": 3, "negative": 1}],
        "keywords": [{"_id": "entrega", "count": 2}],
        "criticisms": [{"_id": "demora", "count": 2}],
        "categories": [{"_id": "DELIVERY", "count": 2}],
    }
    result = ReviewStatisticsService(repository).get_statistics(
        None, None, None, None
    )
    assert result["average_satisfaction"] == 7.33
    assert result["negative_percentage"] == 33.33
    assert result["sentiments"]["POSITIVE"] == 1
    assert result["top_keywords"][0]["keyword"] == "entrega"


def test_usage_missing_metrics():
    repository = Mock()
    repository.get_usage.return_value = {
        "groups": [{
            "_id": "__unknown__",
            "analyses": 2,
            "complete_metric_analyses": 1,
            "input_known": 100,
            "output_known": 25,
            "total_known": 125,
            "input_nulls": 1,
            "output_nulls": 1,
            "total_nulls": 1,
            "model": None,
        }]
    }
    result = ReviewStatisticsService(repository).get_usage(
        None, None, None, None, None, "model"
    )
    assert result["unknown_metric_analyses"] == 1
    assert result["estimated_cost_usd"] is None
    assert result["cost_is_complete"] is False


def test_swagger_exposes_only_three_global_review_routes():
    client = TestClient(app)
    schema = client.get("/openapi.json").json()
    assert set(schema["paths"]) == {
        "/reviews",
        "/reviews/analyze",
        "/reviews/{review_id}/reply",
    }


def test_invalid_pagination_is_rejected():
    client = TestClient(app)
    response = client.get("/reviews/analyses?page=0")
    assert response.status_code == 404


def test_filter_period_is_passed_to_repository():
    repository = Mock()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 2, 1, tzinfo=timezone.utc)
    repository.list_analyses.return_value = ([], 0)
    service = ReviewQueryService(repository)

    service.list_analyses(
        1, 20, "loja", "IFOOD", "COMPLETED", "POSITIVE",
        "LOW", True, start, end
    )

    repository.list_analyses.assert_called_once()
    kwargs = repository.list_analyses.call_args.kwargs
    assert kwargs["tenant_id"] == "loja"
    assert kwargs["sentiment"] == "POSITIVE"
    assert kwargs["start_date"] == start
    assert kwargs["end_date"] == end


def test_post_analyze_endpoint_regression():
    review_service = Mock()
    review_service.integrations.get_link.return_value = {"timezone": "UTC"}
    review_service.import_reviews.return_value = {
        "date_from": "2026-11-23T00:00:00Z",
        "date_to": "2026-11-24T00:00:00Z",
        "fetched": 1,
        "created": 1,
        "updated": 0,
        "pages": 1,
    }
    review_service.analyze.return_value = {
        "requested": 1,
        "available": 1,
        "selected": 1,
        "completed": 1,
        "processing": 0,
        "failed": 0,
        "items": [],
    }
    processing_service = Mock()
    app.dependency_overrides[get_ifood_review_service] = lambda: review_service
    app.dependency_overrides[
        get_review_processing_service
    ] = lambda: processing_service
    try:
        client = TestClient(app)
        response = client.post("/reviews/analyze", json={
            "source": "IFOOD",
            "tenant_id": "default",
            "quantity": 1,
            "date_from": "2026-11-23",
            "date_to": "2026-11-24",
        })
        assert response.status_code == 200
        assert response.json()["completed"] == 1
        review_service.analyze.assert_called_once()
    finally:
        app.dependency_overrides.clear()


def test_statistics_pipeline_has_no_nested_facet():
    collection = Mock()
    collection.aggregate.return_value = [{
        "totals": [],
        "sentiments": [],
        "severities": [],
        "metrics": [],
        "keywords": [],
        "criticisms": [],
        "categories": [],
    }]
    repository = ReviewAnalysisRepository.__new__(ReviewAnalysisRepository)
    repository.collection = collection

    repository.get_statistics()

    pipeline = collection.aggregate.call_args.args[0]
    facet_stages = [stage["$facet"] for stage in pipeline if "$facet" in stage]
    assert len(facet_stages) == 1
    for facet_pipeline in facet_stages[0].values():
        assert not any("$facet" in stage for stage in facet_pipeline)


def test_analysis_identity_migration_marks_legacy_mock_and_changes_index():
    collection = Mock()
    collection.index_information.return_value = {
        "uq_tenant_platform_review": {"key": [
            ("tenant_id", 1), ("platform", 1), ("external_review_id", 1)
        ]}
    }
    database = Mock()
    database.get_collection.return_value = collection

    ReviewAnalysisRepository(database)

    collection.update_many.assert_called_once_with(
        {"external_store_id": {"$exists": False}},
        {"$set": {"external_store_id": "MOCK"}},
    )
    collection.drop_index.assert_called_once_with("uq_tenant_platform_review")
    index_fields = collection.create_index.call_args_list[0].args[0]
    assert ("external_store_id", 1) in index_fields
    assert collection.create_index.call_args_list[0].kwargs["unique"] is True
