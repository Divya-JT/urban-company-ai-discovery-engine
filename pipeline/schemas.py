"""Strict Pydantic contracts for masked AI inputs and derived outputs."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    """Reject coercion and fields that are not part of the contract."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        validate_assignment=True,
    )


EvidenceId = Annotated[str, Field(pattern=r"^ev_[0-9a-f]{32}$")]
Confidence = Annotated[float, Field(strict=True, ge=0, le=1)]
PrivacyStatus = Literal["safe", "masked", "review_required"]
ValidationStatus = Literal["valid", "invalid", "needs_review", "not_run"]
UncertaintyFlag = Literal[
    "not_stated",
    "ambiguous",
    "quote_unverified",
    "unsupported_inference",
    "multiple_stages",
    "source_context_only",
]

RelevanceLabel = Literal["relevant", "not_relevant", "unknown"]
ServiceCategoryLabel = Literal[
    "beauty",
    "cleaning",
    "repairs",
    "appliance_repair",
    "plumbing",
    "electrical",
    "painting",
    "pest_control",
    "instahelp",
    "other",
    "unknown",
]
CustomerContextLabel = Literal[
    "household_service_need",
    "urgent_problem",
    "planned_maintenance",
    "first_time_mention",
    "existing_customer_mention",
    "unknown",
]
JourneyStageLabel = Literal[
    "need_recognition",
    "consideration",
    "service_discovery",
    "booking_confidence",
    "service_in_progress",
    "post_service",
    "repeat_or_switch",
    "unknown",
]
NeedTriggerLabel = Literal[
    "breakdown_or_failure",
    "routine_maintenance",
    "cleanliness_or_appearance",
    "seasonal_need",
    "move_or_event",
    "recommendation",
    "unknown",
]
BookingMotivationLabel = Literal[
    "convenience",
    "trust",
    "quality_expectation",
    "availability",
    "recommendation",
    "app_discovery",
    "price_value",
    "unknown",
]
ExpectedOutcomeLabel = Literal[
    "job_completed",
    "speed",
    "professionalism",
    "quality",
    "transparent_scope",
    "safe_service",
    "unknown",
]
PostServicePerceptionLabel = Literal[
    "positive",
    "negative",
    "mixed",
    "neutral",
    "not_stated",
    "unknown",
]
FutureNeedLabel = Literal[
    "explicit_future_need",
    "routine_or_likely_future_need",
    "no_future_need_stated",
    "unknown",
]
RepeatBarrierLabel = Literal[
    "service_quality",
    "professional_conduct",
    "trust",
    "price_or_value",
    "availability_or_convenience",
    "service_recovery",
    "discoverability",
    "no_barrier_stated",
    "unknown",
]
AlternativeBehaviourLabel = Literal[
    "used_another_provider",
    "used_local_technician",
    "asked_neighbour_or_family",
    "used_whatsapp_recommendation",
    "delayed_service",
    "did_not_book",
    "unknown",
]
CustomerResponseLabel = Literal[
    "booked",
    "considering_booking",
    "rebooked",
    "switched",
    "complained",
    "requested_refund_or_recovery",
    "delayed_or_avoided",
    "unknown",
]
RepeatEvidenceLabel = Literal[
    "explicit_repeat",
    "explicit_non_return",
    "explicit_switch",
    "repeat_intent_only",
    "no_repeat_evidence",
    "unknown",
]
SentimentLabel = Literal["positive", "negative", "mixed", "neutral", "unknown"]


class CodebookLabels(StrictModel):
    """The complete set of dimensions from ``codebook.yaml``."""

    relevance: RelevanceLabel
    service_category: ServiceCategoryLabel
    customer_context: list[CustomerContextLabel] = Field(min_length=1)
    journey_stage: JourneyStageLabel
    need_trigger: list[NeedTriggerLabel] = Field(min_length=1)
    booking_motivation: list[BookingMotivationLabel] = Field(min_length=1)
    expected_outcome: list[ExpectedOutcomeLabel] = Field(min_length=1)
    post_service_perception: PostServicePerceptionLabel
    future_need: FutureNeedLabel
    repeat_barrier: list[RepeatBarrierLabel] = Field(min_length=1)
    alternative_behaviour: list[AlternativeBehaviourLabel] = Field(min_length=1)
    customer_response: CustomerResponseLabel
    unmet_need: str = Field(min_length=1)
    repeat_evidence: RepeatEvidenceLabel
    sentiment: SentimentLabel

    @model_validator(mode="after")
    def validate_multi_label_values(self) -> "CodebookLabels":
        multi_fields = (
            "customer_context",
            "need_trigger",
            "booking_motivation",
            "expected_outcome",
            "repeat_barrier",
            "alternative_behaviour",
        )
        for field_name in multi_fields:
            values = getattr(self, field_name)
            if len(values) != len(set(values)):
                raise ValueError(f"duplicate labels in {field_name}")
            if "unknown" in values and len(values) > 1:
                raise ValueError(f"unknown cannot be combined with another label in {field_name}")
        return self


class MaskedReviewInput(StrictModel):
    """The only customer-record fields permitted in a classification request."""

    evidence_id: EvidenceId
    source: str = Field(min_length=1)
    record_type: Literal["customer_review"]
    rating: int | float | None
    publication_timestamp: str | None
    text_masked: str = Field(min_length=1)
    privacy_status: Literal["safe", "masked"]
    privacy_review_required: Literal[False]


class ClassificationResponse(StrictModel):
    """Strict JSON shape expected directly from the model."""

    evidence_id: EvidenceId
    codebook_labels: CodebookLabels
    supporting_evidence_excerpt: str | None
    explanation: str = Field(min_length=1)
    confidence_level: Confidence
    uncertainty_flags: list[UncertaintyFlag]
    insufficient_evidence: bool

    @model_validator(mode="after")
    def require_evidence_or_insufficient_flag(self) -> "ClassificationResponse":
        if not self.insufficient_evidence and not self.supporting_evidence_excerpt:
            raise ValueError("supporting_evidence_excerpt is required unless evidence is insufficient")
        if len(self.uncertainty_flags) != len(set(self.uncertainty_flags)):
            raise ValueError("uncertainty_flags must not contain duplicates")
        return self


class ClassificationResult(ClassificationResponse):
    """Model response plus status generated by deterministic local validation."""

    validation_status: ValidationStatus = "not_run"
    validation_issues: list[str] = Field(default_factory=list)


class ThemeEvidence(StrictModel):
    """Masked, traceable evidence supplied to a theme-synthesis request."""

    evidence_id: EvidenceId
    source: str = Field(min_length=1)
    excerpt: str = Field(min_length=1)


class ThemeInput(StrictModel):
    """Deterministic aggregate sent to a theme-synthesis request."""

    theme_key: str = Field(min_length=1)
    theme_label: str = Field(min_length=1)
    evidence: list[ThemeEvidence] = Field(min_length=1)
    source_counts: dict[str, int]
    repeat_evidence_counts: dict[str, int]


class ThemeResponse(StrictModel):
    """Strict JSON shape expected from the model for one theme."""

    theme_key: str = Field(min_length=1)
    theme_name: str = Field(min_length=1)
    theme_statement: str = Field(min_length=1)
    unmet_need: str = Field(min_length=1)
    supporting_evidence_ids: list[EvidenceId]
    confidence_level: Confidence
    uncertainty_flags: list[UncertaintyFlag]
    insufficient_evidence: bool

    @model_validator(mode="after")
    def require_theme_evidence_or_insufficient_flag(self) -> "ThemeResponse":
        if not self.insufficient_evidence and not self.supporting_evidence_ids:
            raise ValueError("supporting_evidence_ids is required unless evidence is insufficient")
        if len(self.supporting_evidence_ids) != len(set(self.supporting_evidence_ids)):
            raise ValueError("supporting_evidence_ids must not contain duplicates")
        if len(self.uncertainty_flags) != len(set(self.uncertainty_flags)):
            raise ValueError("uncertainty_flags must not contain duplicates")
        return self


class ThemeResult(ThemeResponse):
    """Theme response plus deterministic validation status."""

    validation_status: ValidationStatus = "not_run"
    validation_issues: list[str] = Field(default_factory=list)
