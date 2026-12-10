from pipeline.classify import build_classification_system_prompt, load_codebook
from pipeline.classify import (
    build_classification_system_prompt,
    compact_reference_examples,
    load_codebook,
)


def test_classification_prompt_uses_dimension_level_unknowns_not_global_abstention():
    prompt = build_classification_system_prompt(load_codebook(), [])

    assert "Classify every dimension independently" in prompt
    assert "do not let uncertainty in one dimension erase evidence in other dimensions" in prompt
    assert "insufficient_evidence is a review-level abstention" in prompt
    assert "If even one customer need, complaint, service interaction" in prompt
    assert "non-empty exact text_masked substring" in prompt



def test_codebook_journey_stage_and_future_need_boundaries():
    codebook = load_codebook()
    journey = codebook["dimensions"]["journey_stage"]["allowed_labels"]
    future = codebook["dimensions"]["future_need"]["allowed_labels"]

    # journey_stage: service_in_progress must not contradict post_service with 'recently delivered'
    assert "recently delivered" not in journey["service_in_progress"].lower()
    assert "active" in journey["service_in_progress"].lower() or "ongoing" in journey["service_in_progress"].lower()
    assert "completed" in journey["post_service"].lower() or "concluded" in journey["post_service"].lower()

    # future_need: clear distinction between silence/ambiguity (unknown) vs explicit disclaimer (no_future_need_stated)
    assert "silent" in future["unknown"].lower() or "does not discuss" in future["unknown"].lower()
    assert "explicit" in future["no_future_need_stated"].lower()


def test_classification_prompt_contains_journey_and_future_need_guidance():
    prompt = build_classification_system_prompt(load_codebook(), [])

    assert "For journey_stage, distinguish active or ongoing in-flight service delivery" in prompt
    assert "For future_need, if the review does not discuss or state future service intentions, assign unknown" in prompt

def test_reference_compaction_preserves_expected_outcome_unknown():
    examples = [
        {
            "text_masked": "The visit was quick.",
            "human_approved_labels": {"expected_outcome": ["unknown"]},
        }
    ]

    compact = compact_reference_examples(examples)

    assert compact[0]["approved_labels"]["expected_outcome"] == ["unknown"]