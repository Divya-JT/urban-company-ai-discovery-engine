from pipeline.evaluate_predictions import evaluate_prediction_rows


CODEBOOK = {
    "dimensions": {
        "relevance": {"type": "single"},
        "themes": {"type": "multi"},
        "notes": {"type": "text"},
    }
}


def _human(evidence_id, relevance="relevant", themes="a"):
    return {
        "evidence_id": evidence_id,
        "relevance": relevance,
        "themes": themes,
        "notes": "",
    }


def _prediction(evidence_id, status, *, error_type="", relevance="relevant", themes="a"):
    return {
        "evidence_id": evidence_id,
        "prediction_status": status,
        "error_type": error_type,
        "validation_status": "valid" if status in {"success", "mocked"} else "not_run",
        "abstained": "false",
        "confidence_level": "0.9" if status == "success" else "",
        "relevance": relevance,
        "themes": themes,
        "notes": "",
    }


def test_not_attempted_records_are_not_counted_as_failures_or_disagreements():
    humans = [_human("a"), _human("b"), _human("c")]
    predictions = [
        _prediction("a", "success"),
        _prediction("b", "not_attempted"),
        _prediction("c", "not_attempted"),
    ]

    metrics, disagreements = evaluate_prediction_rows(
        humans, predictions, CODEBOOK, confidence_is_calibrated=True
    )

    assert metrics["record_count"] == 3
    assert metrics["attempted_record_count"] == 1
    assert metrics["successful_prediction_count"] == 1
    assert metrics["failed_prediction_count"] == 0
    assert metrics["not_attempted_prediction_count"] == 2
    assert metrics["prediction_coverage_rate"] == 1 / 3
    assert metrics["not_attempted_rate"] == 2 / 3
    assert metrics["missing_prediction_count"] == 2
    assert metrics["missing_prediction_rate"] == 2 / 3
    assert metrics["attempted_failure_rate"] == 0
    assert metrics["dimensions"]["relevance"]["support"] == 1
    assert disagreements == []


def test_legacy_not_attempted_error_rows_are_interpreted_as_not_attempted():
    humans = [_human("a"), _human("b")]
    predictions = [
        _prediction("a", "success"),
        _prediction("b", "error", error_type="not_attempted"),
    ]

    metrics, disagreements = evaluate_prediction_rows(
        humans, predictions, CODEBOOK, confidence_is_calibrated=True
    )

    assert metrics["attempted_record_count"] == 1
    assert metrics["failed_prediction_count"] == 0
    assert metrics["not_attempted_prediction_count"] == 1
    assert metrics["attempted_failure_rate"] == 0
    assert disagreements == []


def test_actual_prediction_errors_are_counted_as_attempted_failures():
    humans = [_human("a"), _human("b")]
    predictions = [
        _prediction("a", "success"),
        _prediction("b", "error", error_type="LLMResponseError"),
    ]

    metrics, disagreements = evaluate_prediction_rows(
        humans, predictions, CODEBOOK, confidence_is_calibrated=True
    )

    assert metrics["attempted_record_count"] == 2
    assert metrics["successful_prediction_count"] == 1
    assert metrics["failed_prediction_count"] == 1
    assert metrics["not_attempted_prediction_count"] == 0
    assert metrics["attempted_failure_rate"] == 0.5
    assert len(disagreements) == 1
    assert disagreements[0]["error_category"] == "prediction_missing"


def test_missing_prediction_row_is_reported_as_missing_not_attempted():
    humans = [_human("a")]
    metrics, disagreements = evaluate_prediction_rows(
        humans, [], CODEBOOK, confidence_is_calibrated=True
    )

    assert metrics["attempted_record_count"] == 0
    assert metrics["missing_prediction_count"] == 1
    assert metrics["prediction_coverage_rate"] == 0
    assert metrics["attempted_failure_rate"] is None
    assert len(disagreements) == 1


def test_confidence_distribution_uncalibrated_by_default():
    humans = [_human("a"), _human("b")]
    predictions = [
        _prediction("a", "success"),
        _prediction("b", "success"),
    ]

    metrics, _ = evaluate_prediction_rows(humans, predictions, CODEBOOK)
    conf = metrics["confidence_distribution"]

    assert conf["available"] is True
    assert conf["calibrated"] is False
    assert conf["count"] == 2
    assert conf["mean"] == 0.9


def test_confidence_distribution_calibrated_flag():
    humans = [_human("a")]
    predictions = [_prediction("a", "success")]

    metrics, _ = evaluate_prediction_rows(
        humans, predictions, CODEBOOK, confidence_is_calibrated=True
    )
    conf = metrics["confidence_distribution"]

    assert conf["available"] is True
    assert conf["calibrated"] is True
    assert conf["mean"] == 0.9


def test_confidence_distribution_when_empty():
    humans = [_human("a")]
    predictions = [_prediction("a", "not_attempted")]

    metrics, _ = evaluate_prediction_rows(
        humans, predictions, CODEBOOK, confidence_is_calibrated=False
    )
    conf = metrics["confidence_distribution"]

    assert conf["available"] is False
    assert conf["calibrated"] is False
    assert "No confidence values available" in conf["reason"]

