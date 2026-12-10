"""Final disposition of each processed review (local, deterministic; no model, no API).

Every processed review gets exactly one disposition. Precedence, first that applies:
  pain_point               the rules assigned at least one service pain point
  company_policy_concern   the rules assigned only a category marked service_pain_point: false (company policy, worker treatment)
  no_text                  no letters or digits (emoji or punctuation only)
  review_needed            text the rules can't read (non-Latin script), contradictory or hypothetical evidence,
                           text that contradicts its star rating, a detailed complaint the rules can't attribute, or nothing recognisable
  general_dissatisfaction  a short complaint without a specific pain point ("bad service", "worst app", "avoid")
  feature_request          asks for a service, option or change
  off_topic                not about the customer's own experience (a partner's own account, a job, another kind of app)
  positive_feedback        praise or satisfaction
  neutral_feedback         "ok", "average", "fine"
The star rating is used only to detect a contradiction with the wording, never to assign a disposition on its own.
The word lists were written from the development half of the reviews (Evidence IDs ending 0-7); some corrections were
prompted by held-out reviews, so the held-out half is not an independent check (see docs/rule_based_classification.md).
"""
from __future__ import annotations

import re

from pipeline.rule_classifier import Normalized

W = lambda words: re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])")  # noqa: E731

POSITIVE = W([r"good", r"great", r"excellent", r"nice", r"best", r"awesome", r"amazing", r"superb", r"wonderful", r"fantastic", r"love", r"loved",
              r"lovely", r"perfect", r"perfectly", r"satisf(?:ied|actory|ying)", r"happy", r"helpful", r"thanks?", r"thank you", r"thankyou", r"recommend(?:ed)?",
              r"polite", r"smooth", r"easy", r"convenient", r"useful", r"outstanding", r"brilliant", r"impressive", r"impressed", r"quick", r"timely",
              r"on time", r"value for money", r"worth", r"reliable", r"trustworthy", r"hassle free", r"gud", r"nyc", r"osm", r"awsm", r"badhiya", r"badiya",
              r"accha", r"acha", r"achha", r"achcha", r"mast", r"bdiya", r"wow", r"cool", r"fine service", r"well done", r"keep it up", r"top", r"5 star",
              r"five star", r"fabulous", r"neat", r"clean work", r"professional service", r"very professional", r"skilled", r"expert", r"blessing", r"life saver",
              r"lifesaver", r"exceptional", r"phenomenal", r"marvellous", r"marvelous", r"terrific", r"commendable", r"appreciate\w*", r"pleased", r"pleasant",
              r"delight\w*", r"enjoy\w*", r"comfortable", r"safe", r"friendly",
              # found in the development half: informal words and spellings
              r"super", r"sincere\w*", r"prompt\w*", r"efficient\w*", r"competent", r"cooperative", r"effective", r"elegant", r"magnificent",
              r"intelligent", r"improved", r"well behaved", r"well mannered", r"nicely", r"neatly", r"to my satisfaction", r"customer satisfaction",
              r"usefull", r"achi", r"achhi", r"acchi", r"acchha", r"valo", r"bhalo", r"ek number", r"fab", r"comfort", r"benefit\w*", r"practical",
              r"vetted", r"qualified", r"punctual\w*", r"thanku", r"thanq", r"thnx", r"thx", r"tq", r"ex+[ce]*l+[ae]n?t\w*", r"exilent", r"excellant",
              r"hard ?working", r"work(?:ed|s)? hard", r"well trained", r"trained", r"easier", r"fast", r"swift", r"efficiently", r"wonderfully",
              r"made (?:it|life) easy", r"keep it up", r"will (?:definitely |surely |sure )?(?:tell|suggest|recommend|use again|book again|refer)",
              r"no hidden (?:cost|charges?)", r"(?:issue|problem)s? (?:\w+ ){0,3}(?:resolved|solved|fixed|handled|sorted)",
              # stage 42, development half
              r"done well", r"(?:did|done|works?|worked) (?:\w+ ){0,2}(?:very )?well", r"well (?:managed|experienced|clean\w*|knowledge\w*|organi[sz]ed)", r"(?:done|work(?:ed)?) (?:very )?(?:properly|professionally|nicely|neatly|perfectly)", r"professional(?:ly|s)?", r"satisfaction",
              r"helpfull", r"achaa", r"achi", r"ache se", r"accha kam", r"supar", r"goog", r"geat", r"goid", r"nicw", r"nic", r"peasant experience",
              r"value of money", r"reasonable", r"affordable", r"must have", r"life sav(?:er|iour)", r"one stop", r"trust(?:ed)?", r"honest", r"sincear",
              r"perfection", r"perfectness", r"dedicated", r"knowledgeable", r"committed", r"commitment", r"efficiency", r"hygiene", r"(?:very |work )clean",
              r"neet", r"up ?to the mark", r"quality service", r"repe\w* customer", r"refer", r"congratulations", r"magic", r"jadu", r"dhanyvad", r"dhanyavad",
              r"chhan", r"a?[ex]+[ci]*l+[ae]n?t\w*", r"got help immediately", r"thrilled", r"companion"])
NEGATIVE = W([r"worst", r"worse", r"bad", r"poor", r"pathetic", r"horrible", r"terrible", r"awful", r"disgusting", r"useless", r"rubbish", r"waste",
              r"disappoint\w*", r"frustrat\w*", r"fraud\w*", r"scam\w*", r"cheat\w*", r"hate", r"uninstall\w*", r"avoid", r"irritat\w*", r"annoy\w*",
              r"sucks?", r"fed up", r"bakwas\w*", r"bekar", r"ghatiya", r"ghatia", r"faltu", r"third class", r"not good", r"not recommend\w*",
              r"never (?:again|use|book)", r"dont (?:use|book|download|install)", r"do not (?:use|book|download|install)", r"zero star", r"1 star",
              r"one star", r"no star", r"stupid", r"nonsense", r"ridiculous", r"unacceptable", r"shame", r"cheap mindset", r"greedy", r"loot\w*",
              r"not satisf\w*", r"unsatisf\w*", r"not happy", r"unhappy", r"not worth", r"overhyped", r"overrated", r"hyped", r"trap", r"lousy", r"boycott\w*",
              # found in the development half: misspellings and plain complaint markers
              r"wrst", r"worrest", r"worrst", r"bed (?:service|experience|luk|look|app|company|explanation)", r"bade", r"fake", r"sick", r"no consistency",
              r"inconsisten\w*", r"not able", r"unable", r"cant", r"couldnt", r"unavailable", r"not available", r"missing", r"expired", r"removed",
              r"difficult", r"hard to", r"stuck", r"problems?", r"issues?", r"complain\w*", r"undue", r"not clear", r"not certified", r"nothing except",
              # stage 42, development half
              r"bakwa+s\w*", r"west company", r"wast(?:e|age)? of (?:money|time)", r"mani waste?", r"thu+", r"i dont like", r"shameless", r"3 ?(?:rd)? class",
              r"nit good", r"ganda (?:experience|service|kaam|app)", r"bura (?:experience|service|haal|hal)", r"chi", r"wakk+", r"not work", r"not upto the mark", r"wastage", r"crooked", r"headache", r"loss"])
NEGATED_POSITIVE = re.compile(r"(?<![a-z0-9])(?:not|no|never|isnt|wasnt|arent|werent|dont|doesnt|didnt|nahi|nhi|nai)(?: \w+)? (?:good|great|nice|happy|satisf\w*|helpful|useful|recommend\w*|worth|reliable|easy|best|fast|prompt|punctual|trained|professional|resolved|solved|fixed|trust|trusted|honest|reasonable|affordable)(?![a-z0-9])")
# Praise that contains a complaint word ("the issue was resolved", "no hidden cost") is removed before looking for complaints.
PRAISE_WITH_COMPLAINT_WORD = re.compile(r"(?<![a-z0-9])(?:(?:issue|problem|complaint)s? (?:\w+ ){0,3}(?:resolved|solved|fixed|handled|sorted)|no (?:hidden )?(?:issues?|problems?|complaints?|cost|charges?)"
                                        r"|(?:solve|solves|solved|solving|resolve|resolved|fixed|fix|identified|sorting out|track\w*|solution\w*|ease|handle\w*|taken up) (?:\w+ ){0,4}(?:issues?|problems?|headaches)"
                                        r"|(?:problems?|issues?) (?:it is |they are )?solving|never (?:\w+ )?(?:faced|had) (?:any )?problems?|without any problems?|not disappoint\w*|did not cheat|didnt cheat"
                                        r"|local vendor fraud|dont feel like you have been looted|cant say about)(?![a-z0-9])")
FEATURE = re.compile(r"(?<![a-z0-9])(?:(?:please|pls|plz|kindly|request(?: you)? to|can you|could you|hope you|you should|should(?: also)?|must|need to|needs to|want(?:ed)?)"
                     r" (?:\w+ )?(?:add|provide|include|launch|start|introduce|make|give|allow|extend|bring|enable|offer|increase|improve|update|keep|mention|show|teach|restore|encourage|incorporate)\w*"
                     r"|should be (?:provided|added|increased|extended|incorporated|available)|must be (?:extended|added|provided)|keep (?:monthly|more|regular) \w+ services?"
                     r"|(?:upgrade|improve) (?:your |ur |u r )?(?:features?|futures|app)|would like to (?:assign|add|book) more|(?:start|add) \w+ (?:service|services) please"
                     r"|please (?:\w+ ){0,3}(?:teach|restore|make it|do it|tell)|share (?:your )?contact number|a helpline to|if they (?:\w+ )?(?:purchase|purchas) materials"
                     r"|why (?:there is|is there) no \w+ (?:\w+ )?(?:facility|service|option)|need \w+ (?:vendor|service|option)|better improve by|if that can be|better to add"
                     r"|would be (?:great|nice|better|good|helpful|wonderful)|wish (?:there|you|they|it)|need (?:an |more |a )?options?|add more(?: services)?|more offers"
                     r"|needs? to be (?:updated|improved|revised|reduced|added|changed|shown|extended)|(?:may|might|can|could) be (?:reduced|improved|lowered|better|extended)"
                     r"|can (?:come up with|do better)|i request (?:\w+ ){0,3}to|(?:hire|send|need|employ) more (?:\w+ )?(?:professional|trained|skilled|experienced|maids|helpers)\w*|need more time|more training|"
                     r"i (?:also )?need (?:an? )?\w+ (?:\w+ )?(?:service|cleaning|option)|review the pricing"
                     r"|(?:i|we) (?:want|would like) to (?:give|make) a suggestion|my suggestion|feature request|it would help)(?![a-z0-9])")
NEUTRAL = W([r"ok", r"okay", r"okk", r"okey", r"fine", r"average", r"decent", r"not bad", r"so so", r"good enough", r"theek", r"thik", r"normal", r"satisfactory",
             r"teek tak", r"theek thak", r"works"])
REQUESTED_QUALITY = re.compile(r"(?<![a-z0-9])(?:more|better) (?:\w+ )?(?:professional|trained|skilled|experienced)\w*(?: \w+)?(?![a-z0-9])")
OFF_TOPIC = re.compile(r"(?<![a-z0-9])(?:(?:i am|im|i m|as) (?:a |an )?(?:partner|service partner|professional|beautician|technician|worker|employee|electrician|plumber|carpenter)"
                       r"|(?:my|partner) (?:id|account|profile) (?:\w+ )?(?:block\w*|deactivat\w*|suspend\w*)|(?:want|looking for|need) (?:a )?(?:job|work)|joining|job (?:for|vacancy)|vacancy"
                       r"|registration (?:as|for) (?:a )?partner|police clearance"
                       # stage 42: a partner writing about their own work, a job seeker, another kind of app, or politics
                       r"|(?:my|our) (?:sister|brother|wife|husband|friend) (?:is )?working (?:in |at |for )?(?:uc|urban)|(?:ka |a )?partner (?:hu|hoon|hun)|join ?uc|trainer\w*|incharge"
                       r"|(?:booked|book) a cab|cab|driver|govt of india|anti nationals?)(?![a-z0-9])")

# A longer negative review usually names a problem the rules did not recognise, so it goes to review instead.
GENERIC_MAX_WORDS = 12

VERSION = "1.0.0"  # change whenever a word list or the precedence changes
REVIEWED, RULE, QUEUE = "reviewed_assignment", "rule", "none (human review queue)"
REVIEWER = "Claude-reviewed, not human-validated"

DISPOSITIONS = ["pain_point", "company_policy_concern", "general_dissatisfaction", "feature_request", "positive_feedback", "neutral_feedback", "off_topic", "no_text", "review_needed"]


def feedback_types(norm: str) -> list[str]:
    """Non-pain-point signals in the text; a review can carry several."""
    types = []
    negated_pos = bool(NEGATED_POSITIVE.search(norm))
    if FEATURE.search(norm):
        types.append("feature_request")
    if POSITIVE.search(REQUESTED_QUALITY.sub(" ", NEGATED_POSITIVE.sub(" ", norm))):
        types.append("positive")
    if NEGATIVE.search(PRAISE_WITH_COMPLAINT_WORD.sub(" ", norm)) or negated_pos:
        types.append("negative")
    if NEUTRAL.search(norm):
        types.append("neutral")
    if OFF_TOPIC.search(norm):
        types.append("off_topic")
    return types


def non_service_categories(categories: dict) -> set[str]:
    """Categories reported apart from service pain points (service_pain_point: false in the rules file)."""
    return {name for name, item in categories.items() if (item or {}).get("service_pain_point") is False}


def disposition(result: dict, rating: float | None, text: str, spelling: dict, non_service: set[str]) -> tuple[str, str, list[str]]:
    """(disposition, reason, feedback types) for one processed review."""
    norm = Normalized(text, spelling).text
    types = feedback_types(norm)
    reasons = {r.split(":")[0] for r in result.get("reasons") or ()}
    status = result["classification_status"]
    low, high = rating is not None and rating <= 2, rating is not None and rating >= 4
    words = len(norm.split())
    if status == "classified":
        if set(result["categories"]) - non_service:
            return "pain_point", "rule matched a service pain point", types
        return "company_policy_concern", "rule matched a company-policy or worker-treatment concern only", types
    if "empty_text" in reasons:
        return "no_text", "no letters or digits", types
    if "script_not_covered_by_rules" in reasons:
        return "review_needed", "script not covered by the rules", types
    if status == "ambiguous":
        if reasons & {"contradictory_evidence", "hypothetical_statement", "negated"}:
            return "review_needed", "contradictory, hypothetical or negated evidence", types
        if high:
            return "review_needed", "generic complaint with a 4-5 star rating", types
        if words > GENERIC_MAX_WORDS:
            return "review_needed", "detailed complaint the rules cannot attribute to a pain point", types
        return "general_dissatisfaction", "short generic complaint without a specific pain point", types
    # unmatched from here on
    if "off_topic" in types:
        return "off_topic", "about a partner's own account or a job", types
    if "feature_request" in types and not ("negative" in types and low):
        return "feature_request", "asks for a service, option or change", types
    if "negative" in types and "positive" not in types:
        if high:
            return "review_needed", "negative wording with a 4-5 star rating", types
        if words > GENERIC_MAX_WORDS:
            return "review_needed", "detailed complaint the rules cannot attribute to a pain point", types
        return "general_dissatisfaction", "short negative wording without a specific pain point", types
    if "positive" in types and "negative" not in types:
        return ("review_needed", "positive wording with a 1-2 star rating", types) if low else ("positive_feedback", "praise or satisfaction", types)
    if "positive" in types and "negative" in types:
        return "review_needed", "mixed positive and negative wording without a pain point", types
    if "neutral" in types:
        return ("review_needed", "neutral wording with a 1-2 star rating", types) if low else ("neutral_feedback", "neutral wording", types)
    if "feature_request" in types:
        return "review_needed", "request together with negative wording", types
    return "review_needed", "no recognisable wording", types
