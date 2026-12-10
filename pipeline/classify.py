"""Guarded semantic classification for one masked customer-review record."""

from __future__ import annotations

import json
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

import yaml

from pipeline.privacy import contains_detectable_pii
from pipeline.schemas import (
    ClassificationResponse,
    ClassificationResult,
    MaskedReviewInput,
)
from pipeline.validate import validate_classification_result

if TYPE_CHECKING:  # the local path must not import an LLM SDK
    from pipeline.llm_client import GroqLLMClient


ROOT = Path(__file__).resolve().parents[1]
CODEBOOK_PATH = ROOT / "codebook.yaml"
STATUS = "pilot_ready_not_run"
REFERENCE_GUIDANCE_FIELDS = {
    "relevance",
    "service_category",
    "journey_stage",
    "post_service_perception",
    "repeat_barrier",
    "customer_response",
    "repeat_evidence",
    "expected_outcome",
    "sentiment",
    "unmet_need",
}
REFERENCE_DEFAULT_VALUES = {"unknown", "not_stated", "no_barrier_stated"}


def load_codebook(path: Path = CODEBOOK_PATH) -> dict[str, Any]:
    """Load the fixed YAML codebook without changing or extending it."""
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(document, dict) or not document.get("dimensions"):
        raise ValueError("Codebook must contain a dimensions mapping")
    return document


def build_classification_system_prompt(
    codebook: dict[str, Any],
    reference_examples: list[dict[str, Any]] | None = None,
) -> str:
    """Build the fixed contract prompt with optional approved examples."""
    response_schema = ClassificationResponse.model_json_schema()

    prompt = (
        "Classify one masked Urban Company customer review using only the current record "
        "and codebook. Classify every dimension independently: use unknown/not_stated only "
        "for dimensions the review does not support, and do not let uncertainty in one "
        "dimension erase evidence in other dimensions. "

        "For relevance, determine whether the review describes a customer experience with "
        "Urban Company or one of its products, services, or apps. A clearly stated issue "
        "involving an Urban Company product or app is relevant even if the specific service "
        "category is unfamiliar or cannot be identified. Do not mark such a review "
        "not_relevant merely because its service category is unknown. Use not_relevant only "
        "when the review is clearly unrelated to Urban Company and its products, services, "
        "or apps. Follow the codebook if it provides a more specific relevance definition. "

        "insufficient_evidence is a review-level abstention and must be true only when the "
        "review contains no usable customer-experience signal at all (for example, empty, "
        "unintelligible, or wholly unrelated text). If even one customer need, complaint, "
        "service interaction, app/support issue, or outcome is clearly stated, set "
        "insufficient_evidence=false, classify the supported dimensions, and use unknown "
        "for the rest. Do not infer category, customer history, future booking, churn, or "
        "repeat behaviour. Negative sentiment is not non-return and positive sentiment "
        "is not repeat. "

        "For journey_stage, distinguish active or ongoing in-flight service delivery "
        "(service_in_progress) from completed or concluded service experiences "
        "(post_service); use unknown if neither is described. "

        "For future_need, if the review does not discuss or state future service intentions, "
        "assign unknown; do not assign no_future_need_stated unless the customer explicitly "
        "addresses future continuity and disclaims any need. "

        "Return only a valid JSON object matching the response schema. The supporting "
        "excerpt must be a non-empty exact text_masked substring that directly supports "
        "at least one assigned label whenever usable evidence exists; use null only for "
        "a genuine review-level abstention. Never reconstruct masked identifiers.\n\n"

        "CODEBOOK:\n"
        f"{json.dumps(codebook, ensure_ascii=False, sort_keys=True, separators=(',', ':'))}\n\n"
        "RESPONSE_SCHEMA:\n"
        f"{json.dumps(response_schema, ensure_ascii=False, sort_keys=True, separators=(',', ':'))}"
    )

    if reference_examples:
        prompt += (
            "\n\nAPPROVED HUMAN-LABEL REFERENCE EXAMPLES "
            "(guidance only, not current evidence):\n"
            "Use them to understand label boundaries, never to copy unsupported labels. "
            "Omitted labels were not informative in the example; classify every current "
            "field independently.\n"
            f"{json.dumps(compact_reference_examples(reference_examples), ensure_ascii=False, sort_keys=True, separators=(',', ':'))}"
        )

    return prompt


def compact_reference_examples(reference_examples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only masked text and non-default guidance labels in prompt examples."""
    compact: list[dict[str, Any]] = []
    for example in reference_examples:
        source_labels = example.get("human_approved_labels") or example.get("approved_labels") or {}
        labels: dict[str, Any] = {}
        for field, value in source_labels.items():
            values = value if isinstance(value, list) else [value]
            informative = [item for item in values if str(item) not in REFERENCE_DEFAULT_VALUES]
            if field in REFERENCE_GUIDANCE_FIELDS and field in {"repeat_barrier", "repeat_evidence",  "expected_outcome"}:
                informative = values
            if informative:
                labels[field] = informative if isinstance(value, list) else informative[0]
        compact.append(
            {
                "text_masked": str(example.get("text_masked", "")),
                "approved_labels": labels,
            }
        )
    return compact


def _masked_input(record: dict[str, Any]) -> MaskedReviewInput:
    if record.get("record_type") != "customer_review":
        raise ValueError("Only customer_review records may enter the review classifier")
    if record.get("privacy_status") not in {"safe", "masked"}:
        raise ValueError("Record is marked for privacy review and cannot enter the API pipeline")
    if record.get("privacy_review_required") is not False:
        raise ValueError("Record is marked for privacy review and cannot enter the API pipeline")
    if record.get("privacy_review_reasons"):
        raise ValueError("Record has privacy review reasons and cannot enter the API pipeline")
    text_masked = str(record.get("text_masked") or "").strip()
    if not text_masked:
        raise ValueError("Cannot classify an empty masked review")
    if contains_detectable_pii(text_masked):
        raise ValueError("Masked review still contains detectable PII")
    return MaskedReviewInput(
        evidence_id=record["evidence_id"],
        source=str(record["source"]),
        record_type="customer_review",
        rating=record.get("rating"),
        publication_timestamp=record.get("publication_timestamp"),
        text_masked=text_masked,
        privacy_status=record["privacy_status"],
        privacy_review_required=False,
    )


def classify_record(
    record: dict[str, Any],
    client: GroqLLMClient,
    *,
    codebook: dict[str, Any] | None = None,
    reference_examples: list[dict[str, Any]] | None = None,
) -> ClassificationResult:
    """Classify one masked record and apply deterministic post-validation."""
    codebook = codebook or load_codebook()
    review = _masked_input(record)
    response = client.request_model(
        system_prompt=build_classification_system_prompt(codebook, reference_examples),
        user_payload=review.model_dump(mode="json"),
        response_model=ClassificationResponse,
    )
    issues = validate_classification_result(
        response,
        review.text_masked,
        codebook,
        expected_evidence_id=review.evidence_id,
    )
    if issues:
        status = "invalid"
    elif response.insufficient_evidence or response.uncertainty_flags:
        status = "needs_review"
    else:
        status = "valid"
    return ClassificationResult(
        **response.model_dump(),
        validation_status=status,
        validation_issues=issues,
    )


def classify_records(
    records: Iterable[dict[str, Any]],
    client: GroqLLMClient,
    *,
    codebook: dict[str, Any] | None = None,
    reference_examples: list[dict[str, Any]] | None = None,
    limit: int | None = 1,
    output_path: Path | None = None,
) -> list[ClassificationResult]:
    """Run only an explicit one-record pilot; full-dataset execution is disabled."""
    if limit != 1:
        raise RuntimeError(
            "Full-dataset classification is disabled; Stage 2 permits only an explicit one-record pilot."
        )
    selected = list(islice(records, 1))
    if len(selected) != 1:
        raise ValueError("The classification pilot requires exactly one prepared record")
    result = classify_record(
        selected[0],
        client,
        codebook=codebook,
        reference_examples=reference_examples,
    )
    results = [result]
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(result.model_dump(mode="json"), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return results


def main() -> None:
    print("Stage 2 classification is implemented but no provider call was executed.")


if __name__ == "__main__":
    main()
