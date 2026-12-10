"""Privacy-safe metrics and disagreement analysis for golden-set predictions."""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable


def _split_multi(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    return frozenset(part.strip() for part in str(value).split("|") if part.strip())


def _parse_value(value: Any, field_type: str) -> str | frozenset[str]:
    return _split_multi(value) if field_type == "multi" else str(value or "").strip()


def _display_value(value: str | frozenset[str]) -> str:
    if isinstance(value, frozenset):
        return "|".join(sorted(value))
    return value


def _is_unknown(value: str | frozenset[str]) -> bool:
    return value == "unknown" or value == frozenset({"unknown"})


def _is_not_attempted(prediction: dict[str, Any] | None) -> bool:
    """Support current and legacy rows for intentionally unattempted records."""
    if prediction is None:
        return False
    return (
        prediction.get("prediction_status") == "not_attempted"
        or (
            prediction.get("prediction_status") == "error"
            and prediction.get("error_type") == "not_attempted"
        )
    )


def _is_attempted_prediction(prediction: dict[str, Any] | None) -> bool:
    if prediction is None or _is_not_attempted(prediction):
        return False
    return prediction.get("prediction_status") in {"success", "mocked", "error"}


def _safe_ratio(numerator: int | float, denominator: int | float) -> float | None:
    return numerator / denominator if denominator else None


def _prf(true_positive: int, false_positive: int, false_negative: int) -> dict[str, float | None]:
    precision = _safe_ratio(true_positive, true_positive + false_positive)
    recall = _safe_ratio(true_positive, true_positive + false_negative)
    precision = 0.0 if precision is None else precision
    recall = 0.0 if recall is None else recall
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    return {"precision": precision, "recall": recall, "f1": f1}


def _single_label_metrics(
    human_values: list[str],
    predicted_values: list[str],
) -> dict[str, Any]:
    labels = sorted(set(human_values) | set(predicted_values))
    confusion = Counter(zip(human_values, predicted_values))
    per_label: dict[str, Any] = {}
    for label in labels:
        true_positive = confusion[(label, label)]
        false_positive = sum(count for (human, predicted), count in confusion.items() if predicted == label and human != label)
        false_negative = sum(count for (human, predicted), count in confusion.items() if human == label and predicted != label)
        per_label[label] = {
            "support": sum(count for (human, _), count in confusion.items() if human == label),
            **_prf(true_positive, false_positive, false_negative),
        }
    correct = sum(human == predicted for human, predicted in zip(human_values, predicted_values))
    macro = {}
    for metric in ("precision", "recall", "f1"):
        values = [per_label[label][metric] for label in labels]
        macro[metric] = sum(values) / len(values) if values else None
    return {
        "metric_type": "single_label",
        "scored": True,
        "support": len(human_values),
        "accuracy": _safe_ratio(correct, len(human_values)),
        "micro": _prf(correct, len(human_values) - correct, len(human_values) - correct),
        "macro": macro,
        "per_class": per_label,
        "confusion_matrix": {
            human: {predicted: confusion[(human, predicted)] for predicted in labels}
            for human in labels
        },
    }


def _multi_label_metrics(
    human_values: list[frozenset[str]],
    predicted_values: list[frozenset[str]],
) -> dict[str, Any]:
    labels = sorted(set().union(*human_values, *predicted_values)) if human_values else []
    per_label: dict[str, Any] = {}
    total_true_positive = total_false_positive = total_false_negative = 0
    for label in labels:
        true_positive = sum(label in human and label in predicted for human, predicted in zip(human_values, predicted_values))
        false_positive = sum(label not in human and label in predicted for human, predicted in zip(human_values, predicted_values))
        false_negative = sum(label in human and label not in predicted for human, predicted in zip(human_values, predicted_values))
        total_true_positive += true_positive
        total_false_positive += false_positive
        total_false_negative += false_negative
        per_label[label] = {
            "support": sum(label in human for human in human_values),
            **_prf(true_positive, false_positive, false_negative),
        }
    exact_matches = sum(human == predicted for human, predicted in zip(human_values, predicted_values))
    macro = {}
    for metric in ("precision", "recall", "f1"):
        values = [per_label[label][metric] for label in labels]
        macro[metric] = sum(values) / len(values) if values else None
    return {
        "metric_type": "multi_label",
        "scored": True,
        "support": len(human_values),
        "exact_match_accuracy": _safe_ratio(exact_matches, len(human_values)),
        "micro": _prf(total_true_positive, total_false_positive, total_false_negative),
        "macro": macro,
        "per_label": per_label,
    }


def _unknown_summary(human_values: list[Any], predicted_values: list[Any]) -> dict[str, int]:
    human_unknown = sum(_is_unknown(value) for value in human_values)
    predicted_unknown = sum(_is_unknown(value) for value in predicted_values)
    matching_unknown = sum(
        _is_unknown(human) and _is_unknown(predicted)
        for human, predicted in zip(human_values, predicted_values)
    )
    return {
        "human_unknown_count": human_unknown,
        "predicted_unknown_count": predicted_unknown,
        "matching_unknown_count": matching_unknown,
    }


def build_disagreement_rows(
    human_rows: Iterable[dict[str, Any]],
    prediction_rows: Iterable[dict[str, Any]],
    codebook: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return label disagreements without including customer text."""
    predictions = {str(row.get("evidence_id", "")): row for row in prediction_rows}
    disagreements: list[dict[str, Any]] = []
    for human_row in human_rows:
        evidence_id = str(human_row.get("evidence_id", ""))
        prediction = predictions.get(evidence_id)
        if _is_not_attempted(prediction):
            continue
        if prediction is None or prediction.get("prediction_status") == "error":
            disagreements.append(
                {
                    "evidence_id": evidence_id,
                    "dimension": "__record__",
                    "human_value": "",
                    "ai_value": "",
                    "error_category": "prediction_missing",
                    "unsupported_inference": False,
                    "prediction_status": "missing",
                }
            )
            continue
        for dimension, definition in (codebook.get("dimensions") or {}).items():
            if definition.get("type") == "text":
                continue
            human_value = _parse_value(human_row.get(dimension), definition["type"])
            predicted_value = _parse_value(prediction.get(dimension), definition["type"])
            if human_value == predicted_value:
                continue
            human_unknown = _is_unknown(human_value)
            predicted_unknown = _is_unknown(predicted_value)
            if human_unknown and not predicted_unknown:
                category = "unsupported_inference"
                unsupported = True
            elif predicted_unknown and not human_unknown and prediction.get("abstained") == "true":
                category = "abstention_on_human_supported_label"
                unsupported = False
            else:
                category = "label_disagreement"
                unsupported = False
            disagreements.append(
                {
                    "evidence_id": evidence_id,
                    "dimension": dimension,
                    "human_value": _display_value(human_value),
                    "ai_value": _display_value(predicted_value),
                    "error_category": category,
                    "unsupported_inference": unsupported,
                    "prediction_status": prediction.get("prediction_status", "unknown"),
                }
            )
    return disagreements


def evaluate_prediction_rows(
    human_rows: Iterable[dict[str, Any]],
    prediction_rows: Iterable[dict[str, Any]],
    codebook: dict[str, Any],
    *,
    confidence_is_calibrated: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Calculate dimension metrics and a privacy-safe disagreement list."""
    humans = list(human_rows)
    predictions = list(prediction_rows)
    prediction_by_id = {str(row.get("evidence_id", "")): row for row in predictions}
    missing_records = 0
    invalid_records = 0
    attempted_records = 0
    not_attempted_records = 0
    failed_records = 0
    successful_records = 0
    abstentions = 0
    confidences: list[float] = []
    dimensions_report: dict[str, Any] = {}

    for human_row in humans:
        prediction = prediction_by_id.get(str(human_row.get("evidence_id", "")))
        if prediction is None:
            missing_records += 1
            continue
        if _is_not_attempted(prediction):
            not_attempted_records += 1
            missing_records += 1
            continue
        if not _is_attempted_prediction(prediction):
            missing_records += 1
            continue
        attempted_records += 1
        if prediction.get("prediction_status") == "error":
            failed_records += 1
            missing_records += 1
            if prediction.get("error_type") in {"ValidationError", "LLMResponseError"}:
                invalid_records += 1
            continue
        successful_records += 1
        if prediction.get("validation_status") == "invalid" or prediction.get("error_type") in {
            "ValidationError",
            "LLMResponseError",
        }:
            invalid_records += 1
        if prediction.get("abstained") == "true":
            abstentions += 1
        confidence = str(prediction.get("confidence_level", "") or "").strip()
        if confidence:
            try:
                confidences.append(float(confidence))
            except ValueError:
                pass

    for dimension, definition in (codebook.get("dimensions") or {}).items():
        field_type = definition.get("type")
        if field_type == "text":
            dimensions_report[dimension] = {
                "scored": False,
                "metric_type": "text",
                "reason": "free_text_dimension_not_scored_as_categorical_accuracy",
                "support": len(humans),
            }
            continue
        comparable_human: list[Any] = []
        comparable_prediction: list[Any] = []
        for human_row in humans:
            prediction = prediction_by_id.get(str(human_row.get("evidence_id", "")))
            if (
                prediction is None
                or prediction.get("prediction_status") == "error"
                or _is_not_attempted(prediction)
                or not _is_attempted_prediction(prediction)
            ):
                continue
            human_value = _parse_value(human_row.get(dimension), field_type)
            predicted_raw = prediction.get(dimension, "")
            if predicted_raw in (None, ""):
                continue
            comparable_human.append(human_value)
            comparable_prediction.append(_parse_value(predicted_raw, field_type))
        if field_type == "multi":
            metrics = _multi_label_metrics(comparable_human, comparable_prediction)
        else:
            metrics = _single_label_metrics(comparable_human, comparable_prediction)
        metrics["unknown_summary"] = _unknown_summary(comparable_human, comparable_prediction)
        dimensions_report[dimension] = metrics

    disagreements = build_disagreement_rows(humans, predictions, codebook)
    metrics_report = {
        "record_count": len(humans),
        "prediction_record_count": len(predictions),
        "attempted_record_count": attempted_records,
        "successful_prediction_count": successful_records,
        "failed_prediction_count": failed_records,
        "not_attempted_prediction_count": not_attempted_records,
        # Coverage is successful predictions divided by all eligible records.
        "prediction_coverage_rate": _safe_ratio(successful_records, len(humans)),
        "not_attempted_rate": _safe_ratio(not_attempted_records, len(humans)),
        # Missing rate remains a whole-cohort coverage measure; failures and
        # not-attempted records are separately itemized above.
        "missing_prediction_count": missing_records,
        "missing_prediction_rate": _safe_ratio(missing_records, len(humans)),
        "attempted_failure_rate": _safe_ratio(failed_records, attempted_records),
        "invalid_label_rate": _safe_ratio(invalid_records, attempted_records),
        "abstention_rate": _safe_ratio(abstentions, successful_records),
        "confidence_distribution": (
            {
                "available": True,
                "calibrated": bool(confidence_is_calibrated),
                "count": len(confidences),
                "minimum": min(confidences),
                "maximum": max(confidences),
                "mean": sum(confidences) / len(confidences),
            }
            if confidences
            else {
                "available": False,
                "calibrated": bool(confidence_is_calibrated),
                "reason": "No confidence values available",
            }
        ),
        "human_ai_disagreement_count": len(disagreements),
        "dimensions": dimensions_report,
    }
    return metrics_report, disagreements
