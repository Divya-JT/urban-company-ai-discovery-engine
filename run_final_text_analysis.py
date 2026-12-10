from pathlib import Path
import json, re, shutil
from collections import Counter

from dashboard.data import load_dashboard_data

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "export"
OUT.mkdir(parents=True, exist_ok=True)

# Preserve existing exports before replacing them.
for name in ("customer_themes.json", "product_opportunities.json"):
    p = OUT / name
    backup = p.with_name(p.stem + "_before_text_analysis" + p.suffix)
    # Never overwrite an existing backup: a rerun must not destroy the
    # original pre-keyword-analysis exports kept as evidence.
    if p.exists() and not backup.exists():
        shutil.copy2(p, backup)

data = load_dashboard_data()
reviews = data.safe_reviews.to_dict("records")
reviews = [
    r for r in reviews
    if str(r.get("text_masked") or "").strip()
    and r.get("record_type") == "customer_review"
]
print(f"Eligible masked reviews analysed: {len(reviews)}")

DEFS = [
("theme_support_resolution","Customer Support & Issue Resolution",
 ["customer care","customer service","support","help","chatbot","chatboot","bot","ticket","refund","executive","helpline","resolution","complain","complaint","contact","helpless"]),
("theme_service_quality","Service Quality & Incomplete Outcomes",
 ["poor","worst","bad service","damage","stain","incomplete","not working","repair","quality","broken","half done","cleaning","clean properly"]),
("theme_professional_conduct","Professional Conduct & Trust",
 ["rude","behaviour","behavior","attitude","unprofessional","cash","offline","argue","demanded","shout","misbehave","threat"]),
("theme_booking_scheduling","Booking, Scheduling & Arrival Reliability",
 ["late","delay","reschedule","booked","slot","available","schedule","cancel","cancelled","wait","not arrived","no show","timing"]),
("theme_pricing_transparency","Pricing & Unexpected Charges",
 ["price","charged","cost","money","expensive","extra","overpriced","cheat","quote","inspection","spare","bill","hidden","more money"]),
("theme_app_discovery","App Usability & Service Discovery",
 ["app","application","location","area","serviceable","pincode","search","navigate","login","otp","crash","not available","address"])
]

themes = []
for tid, name, keywords in DEFS:
    matches = []
    for r in reviews:
        txt = str(r.get("text_masked") or "")
        low = txt.casefold()
        found = [k for k in keywords if k in low]
        if found:
            matches.append((r, found))
    if not matches:
        continue
    sources = Counter(str(r.get("source") or "unknown") for r, _ in matches)
    ratings = [int(r["rating"]) for r, _ in matches if str(r.get("rating","")).isdigit()]
    excerpts = []
    for r, found in matches[:5]:
        excerpts.append({
            "evidence_id": str(r.get("evidence_id")),
            "source": str(r.get("source") or "unknown"),
            "excerpt": str(r.get("text_masked"))[:400],
            "rating": r.get("rating"),
            "matched_terms": found
        })
    themes.append({
        "theme_id": tid,
        "theme_name": name,
        "description": "Reviews containing one or more predefined keyword signals for this topic. Keyword matches are indicative, not human-confirmed classifications.",
        "supporting_review_count": len(matches),
        "source_distribution": dict(sources),
        "relevant_service_categories": ["Not classified in full-corpus text analysis"],
        "representative_masked_excerpts": excerpts,
        "evidence_ids": [str(r.get("evidence_id")) for r, _ in matches],
        "experience_breakdown": {
            "positive": sum(x >= 4 for x in ratings),
            "negative": sum(x <= 2 for x in ratings),
            "mixed": 0,
            "neutral": sum(x == 3 for x in ratings)
        },
        "repeat_related_evidence": {
            "explicit_non_return": 0,
            "explicit_repeat": 0,
            "explicit_switch": 0,
            "repeat_intent_only": 0,
            "no_repeat_evidence": len(matches)
        },
        "confidence_and_limitations": {
            "confidence_level": "Exploratory keyword signal",
            "mean_model_confidence": None,
            "source_coverage": list(sources),
            "sample_limitation": "Public reviews have negative reporting bias and keyword matching can produce false positives and miss relevant wording.",
            "repeat_booking_limitation": "Public reviews do not establish customer-level 90-day repeat booking."
        },
        "analysis_method": "full_corpus_masked_text_keyword_match",
        "matched_keyword_count": sum(len(found) for _, found in matches)
    })

themes.sort(key=lambda x: x["supporting_review_count"], reverse=True)

opportunity_map = {
"theme_support_resolution": ("Service recovery and escalation redesign","Reduce friction when customers report unresolved service problems."),
"theme_service_quality": ("Quality assurance and rework assurance","Improve job completion checks and provide a clear route to rework."),
"theme_professional_conduct": ("Partner conduct and trust controls","Strengthen partner conduct standards and reporting mechanisms."),
"theme_booking_scheduling": ("Reliable booking and proactive delay communication","Improve arrival reliability, rescheduling transparency and customer updates."),
"theme_pricing_transparency": ("Upfront pricing and digital approval","Make add-on charges and scope changes transparent before work proceeds."),
"theme_app_discovery": ("Serviceability and discovery clarity","Make available services, locations and booking options easier to understand.")
}
opportunities = []
for theme in themes:
    title, intervention = opportunity_map[theme["theme_id"]]
    count = theme["supporting_review_count"]
    opportunities.append({
        "opportunity_id": "opp_" + theme["theme_id"].replace("theme_",""),
        "opportunity_name": title,
        "theme_id": theme["theme_id"],
        "theme_name": theme["theme_name"],
        "customer_problem": theme["description"],
        "supporting_evidence": {
            "supporting_review_count": count,
            "evidence_ids": theme["evidence_ids"],
            "representative_excerpts": theme["representative_masked_excerpts"][:4]
        },
        "relevant_customer_segment": "Customers reporting this experience; segment not independently identified",
        "journey_stage": "To be validated",
        "root_cause_or_hypothesis": "Product hypothesis inferred from the observed review topic; not established causality.",
        "proposed_product_intervention": intervention,
        "expected_customer_outcome": "A more reliable and transparent service experience.",
        "relevant_success_metrics": [
            "90-day repeat booking rate",
            "Issue resolution time",
            "Post-service CSAT",
            "Booking cancellation rate"
        ],
        "confidence_level": "Exploratory",
        "risks_and_limitations": "Prioritisation is directional and based on public-review keyword matches, not causal or population-level evidence.",
        "factor_scores": {},
        "composite_score": None,
        "ranking_basis": "Supporting keyword-match count only; not a validated impact score."
    })

opportunities.sort(key=lambda x: x["supporting_evidence"]["supporting_review_count"], reverse=True)
for i, opp in enumerate(opportunities, 1):
    opp["rank"] = i

(OUT / "customer_themes.json").write_text(json.dumps(themes, indent=2, ensure_ascii=False), encoding="utf-8")
(OUT / "product_opportunities.json").write_text(json.dumps(opportunities, indent=2, ensure_ascii=False), encoding="utf-8")

# Output checks
for filename in ("customer_themes.json", "product_opportunities.json"):
    obj = json.loads((OUT / filename).read_text(encoding="utf-8"))
    assert isinstance(obj, list)
    assert all(isinstance(x, dict) for x in obj)

print("\n=== ANALYSIS COMPLETE ===")
print(f"Reviews analysed: {len(reviews)}")
print(f"Themes generated: {len(themes)}")
print(f"Opportunities generated: {len(opportunities)}")
print("\n=== THEME SIGNAL COUNTS ===")
for t in themes:
    print(f"{t['theme_name']}: {t['supporting_review_count']}")
print("\nExports saved:")
print(OUT / "customer_themes.json")
print(OUT / "product_opportunities.json")
print("\nMethod: masked full-corpus keyword analysis; no LLM calls.")
