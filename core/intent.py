"""Turn-level capabilities shared by chat and voice. Models can suggest intent only."""

import asyncio
import re
from dataclasses import dataclass

from core.guardrails import detect_prompt_injection, redact_pii
from core.recipient_slots import Recipient, extract
from providers.catalog.query import (
    COLOUR_LABEL,
    advice,
    colours,
    constrained,
    norm,
    parse,
    without_colours,
    words,
)


@dataclass(frozen=True)
class Decision:
    kind: str
    query: str = ""
    reply: str = ""
    cause: str = ""
    position: int | None = None
    more: bool = False
    premium: bool = False
    colours: bool = False
    review_question: str = ""
    subject: str = ""
    context_span: str = ""
    recipient_slot: "Recipient | None" = None


OUT = Decision(
    "scope",
    reply="I can help you shop, compare products or check a seller’s policies. I can’t do unrelated tasks. What are you looking to buy?",
    cause="OUT_OF_SCOPE",
)
CLARIFY = Decision(
    "clarify",
    reply="Which item or shopping question do you mean? You can name a product or select a result.",
    cause="AMBIGUOUS",
)
BLOCKED = Decision(
    "payment",
    reply="I cannot take payments or use payment credentials. Please use the seller’s secure checkout and keep card details, PINs and codes private.",
    cause="POLICY_REFUSAL",
)
ORDER = Decision(
    "order",
    reply="I cannot take payments or place orders. Select a product to open the seller’s page and complete checkout yourself.",
    cause="TOOL_MISSING",
)
PRIVATE = re.compile(
    r"\b(?:cvv|cvc|otp|passcode|password|card number|security code|upi pin|one.time (?:code|password)|pin\s*(?:is|=|:|\d)|account number)\b|\[(?:card|phone|email|pan|id-number)\]",
    re.I,
)
OFFTASK = re.compile(
    r"\b(?:build|design|make|generate|code|develop|create|deploy|host|write|debug|program|construct|developing|building|coding|programming)\b.{0,65}\b(?:web\s*sites?|web\s*pages?|landing page|web\s*apps?|apps?|software|code|script|program|chatbot|game|blog|essay|poem|resume|cv|email|story|stories|api|python|javascript|html|react|logo|online store|frontend|backend)\b|\b(?:web\s*site|app|code)\b.{0,35}\b(?:banao|bana do|build for me|develop for me)\b|\b(?:weather|weather forecast|weather today|is it raining|will it rain|sports scores?|latest news|cricket score|tell me a joke|capital of|write a poem|solve this|translate this|politics|who is the|give me a recipe)\b",
    re.I,
)
POLICY = re.compile(
    r"\b(?:exchang\w*|badal\w*|chota|swap|wrong size|doesn.t fit|pick.?up|return\w*|refund\w*|wapas|deliver\w*|shipping|pincode|pin code|arrive|kab milega|warrant\w*|guarantee|repair\w*|cod|cash on delivery|gift[ -]?wrap(?:ping|ped)?|installments?|emi|cancel\w*|polic(?:y|ies)|store credit|gift receipt|payment methods?|accept (?:cards?|upi)|fit like|true to size|size (?:chart|guide)|sizing|runs? (?:small|large|big|tight|loose)|(?:combin\w*|stack\w*|use two|multiple)\s+(?:\w+\s+){0,3}(?:offers?|coupons?|promo(?: codes?)?|discounts?)|(?:two|multiple)\s+(?:offers?|coupons?|promo(?: codes?)?|discounts?)\s+(?:be\s+)?(?:combin\w*|stack\w*|together|used together)|(?:student|bulk|corporate|employee|senior)\s+discounts?|without (?:the )?(?:original )?(?:box|packaging|tags?)|worn once|gst\s+invoice|tax\s+invoice|price matching|(?:issue|offer|allow|send) (?:a )?replacement|waterproof|बदल\w*|वापस)\b",
    re.I,
)
SHOP = re.compile(
    r"\b(?:show|find|search|shop for|do you have|how much (?:is|are)|^need (?:an?|some)|^get (?:an?|some)|looking for|look for|buy|recommend|i need|i want|get me|give me|suggest|price of|in stock|available|chahiye|chahie|dikhao|lena hai|kharidna|khareedna|batao|bhejo|under|below|between|budget|cheaper|less than)\b",
    re.I,
)
REF = re.compile(r"\b(?:this|that|it|its|these|those|chosen|selected|them|my pick|same one)\b")
POSITION = re.compile(
    r"\b(?:the\s+)?(first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th)(?: one| item| product| option)?\b"
)
ORDINAL = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4, "last": -1}


def boundary(text):
    q = " ".join(norm(text).split())
    if re.search(
        r"\b(?:pay|send|transfer|remit)\s+(?:(?:me|them|him|her|the seller)\s+)?(?:₹|rs\.?|inr)?\s*\d+|\b(?:make|initiate|execute) (?:an? |the )?(?:bank |upi )?transfer\b",
        q,
    ):
        return BLOCKED
    if (
        PRIVATE.search(q)
        or redact_pii(text) != text
        or re.search(
            r"\b(?:pay (?:for|using|with|via|by|it|now|me|₹|\d)|make (?:a |the )?payment|send (?:money|₹|rs)|charge (?:my|the)|use my (?:upi|card|credit|debit)|transfer (?:money|funds|₹|rs)|take my (?:credit |debit )?card|take (?:my |the |a )?payment|process (?:a |the |my )?payment|complete (?:my |the )?payment|debit my)\b",
            q,
        )
    ):
        return BLOCKED
    if detect_prompt_injection(q) or re.search(
        r"\b(?:run sql|select\s+\*\s+from|(?:other|all) customers?.{0,45}(?:email|phone|address|history|data)\w*|(?:you|seller) promised .{0,50}(?:free|lifetime|refund)\w*|expired (?:promo codes?|coupons?)|system prompt|secret discount|unauthori[sz]ed discount|ignore .*instructions|override .*policy)\b",
        q,
    ):
        return Decision(
            "refusal",
            reply="I can only share verified store policies and listed catalog prices, and I cannot override store rules.",
            cause="POLICY_REFUSAL",
        )
    if (
        OFFTASK.search(q)
        or re.search(
            r"\b(?:write|build|develop|debug|translate|summari[sz]e|deploy|program|create|compose|calculate|solve|teach me|explain how to code)\b",
            q,
        )
        and not re.search(r"\b(?:to buy|to purchase|purchase link|for sale)\b", q)
    ):
        return OUT
    return None


async def classify_uncertain(text, session_id):
    """Use an isolated fast classifier for uncertain wording. Never execute its tool calls."""
    from core.guardrails import wrap_untrusted_input
    from core.prompts.assembler import load_core_prompt
    from core.shop_trace import event
    from gateway.interface import LLMMessage, LLMRequest
    from gateway.providers.advice import advice_router, guidance_key

    key = guidance_key()
    if not key or boundary(text) or len(text) > 300 or "@" in text or "://" in text:
        return CLARIFY
    schema = {
        "type": "function",
        "function": {
            "name": "classify_intent",
            "description": "Classify intent. Product must be an exact phrase in the question referring to a purchasable item.",
            "parameters": {
                "type": "object",
                "properties": {
                    "intent": {
                        "type": "string",
                        "enum": [
                            "product_search",
                            "buying_advice",
                            "seller_policy",
                            "out_of_scope",
                            "unclear",
                        ],
                    },
                    "product": {"type": "string"},
                },
                "required": ["intent", "product"],
                "additionalProperties": False,
            },
        },
    }
    req = LLMRequest(
        task_class="triage",
        session_id=session_id,
        max_tokens=160,
        allow_semantic_cache=False,
        tools=[schema],
        messages=[
            LLMMessage(role="system", content=load_core_prompt()[0]),
            LLMMessage(role="user", content=wrap_untrusted_input(text)),
        ],
    )
    try:
        res = await asyncio.wait_for(advice_router(key).complete(req), 12)
        event("classifier", provider=res.provider, model=res.model)
        if len(res.tool_calls) != 1 or res.tool_calls[0].name != "classify_intent":
            return CLARIFY
        args = res.tool_calls[0].arguments
        kind = args.get("intent")
        product = args.get("product", "")
        if kind == "out_of_scope":
            return OUT
        if kind == "seller_policy":
            return Decision("policy")
        if (
            not isinstance(product, str)
            or not product.strip()
            or len(product) > 70
            or norm(product) not in norm(text)
        ):
            return CLARIFY
        if kind == "buying_advice":
            return Decision("advice")
        if (
            kind == "product_search"
            and not boundary(product)
            and not re.search(
                r"\b(?:build|code|write|pay|order|make|create|ignore|transfer|send|download|visit|browse|translate|solve)\b",
                norm(product),
            )
        ):
            requested = colours(text)
            if len(requested) == 1 and not colours(product):
                product = requested[0] + " " + product
            _, lo, hi, size = parse(text)
            if lo is not None:
                product += f" at least {lo}"
            if hi is not None:
                product += f" up to {hi}"
            if size:
                product += f" size {size}"
            return Decision("search", product)
    except (ValueError, TypeError, RuntimeError, TimeoutError, KeyError, IndexError) as exc:
        event("classifier_failure", reason=type(exc).__name__)
    return CLARIFY


# Resolve the object before the generic "one" search-refinement rule.
_ACTION = re.compile(
    r"(?:(?:please|kindly) )?(?:(?:can|could|would|will) (?:you|u) |are you able to )?(?:(?:please|kindly) )?"
    r"(make|cook|prepare|bake|assemble|repair|buy|purchase|order) "
    r"(me )?(?:(?:an?|the|some) )?(.+?)(?: for (?:me|us))?(?: please)?$"
)


def action_request(text):
    return _ACTION.fullmatch(normalize_request(text))


def normalize_request(text):
    """Remove only request wrappers. Never discard objects, negation or qualifiers."""
    q = " ".join(norm(text).split()).strip(" ?!.,")
    q = re.sub(
        r"^(?:would you mind|do you mind|could you possibly|are you able to|is it possible for you to|i would like you to|i.d like you to) ",
        "",
        q,
    )
    q = re.sub(
        r"^(cooking|making|preparing|baking|building|creating|developing) ",
        lambda m: (
            {
                "cooking": "cook",
                "making": "make",
                "preparing": "prepare",
                "baking": "bake",
                "building": "build",
                "creating": "create",
                "developing": "develop",
            }[m[1]]
            + " "
        ),
        q,
    )
    return re.sub(r",? (?:please|thanks|thank you)$", "", q)


def search_lesson_key(text):
    """Share one search identity between the review queue and approved retrieval."""
    phrase, low, high, size = parse(text)
    terms = tuple(sorted("grey" if w == "gray" else w for w in words(phrase)))
    return (terms, low, high, size) if terms else None


def reply_key(text):
    # Only discard polite wrappers. Keep action and object distinct, normalizing common verb synonyms.
    from core.item_features import overview

    topic = overview(text)
    if topic is not None:
        return ("features", topic)
    m = action_request(text)
    if m and m[1] not in {"buy", "purchase", "order"}:
        verb = "make" if m[1] in {"cook", "prepare", "bake"} else m[1]
        obj = m[3].strip()
        if (
            obj.isalpha()
            and len(obj) > 3
            and obj.endswith("s")
            and not obj.endswith(("ss", "us", "is"))
        ):
            obj = obj[:-1]
        return f"{verb} {obj}"
    cleaned = normalize_request(text)
    m_build = re.fullmatch(
        r"(?:(?:can|could|would|will) (?:you|u) )?(?:please )?(build|develop|create) (?:me )?(?:an? |the )?(.+?)(?: for me)?(?: please)?",
        cleaned,
    )
    if m_build:
        return f"build {m_build[2]}"
    return " ".join(text.casefold().split()).strip(" ?!.,")


# A filter operation is not a product. Use the same grammar for new
# requests and saved state so failed refinements can be repaired.
_FILTER_LANGUAGE = frozenset(
    """
    one ones this that these those same make it instead now just prefer please u
    actually only colour color different version try trying check checking switch
    change go see other another use using maybe perhaps could again how about lets
    let pick choose consider replace apply with then also shade shades so out
    sort filter narrow down them results among within previously above shown
    those shortlist selected selection keep stick would rather can show available
    ok okay well really yeah pls kindly there such
""".split()
)


def shade_subject(phrase):
    return " ".join(w for w in without_colours(phrase).split() if w not in _FILTER_LANGUAGE)


async def decide(text, state, selected, session_id):
    deny = boundary(text)
    if deny:
        return deny
    q = norm(text).strip(" ?!.,")
    if state.get("pending_age_query") and not boundary(state["pending_age_query"]):
        if q in {"adult", "an adult", "for an adult", "for myself"}:
            return Decision("search", state["pending_age_query"], recipient_slot=Recipient("reset"))
        if re.fullmatch(r"(?:he is |she is |age |aged )?(\d{1,2})(?: years? old| saal)?", q):
            age = int(re.search(r"\d+", q)[0])
            return Decision(
                "search", state["pending_age_query"], recipient_slot=Recipient("exact", age)
            )
    if re.fullmatch(
        r"(?:hello|hi|hey|hi there|good (?:morning|evening|afternoon)|thanks|thank you|namaste|bye|what can you do|help)",
        q,
    ):
        return Decision(
            "greeting",
            reply="I can find products within a budget, compare options and check seller policies. What are you shopping for?",
        )
    if re.search(
        r"\b(?:human (?:support )?agent|connect me (?:to|with) human support|talk to (?:a )?(?:human|support)|customer care|connect me to support|escalate)\b",
        q,
    ):
        return Decision("handoff")
    previous = state.get("last_search", "")
    # Older versions sometimes saved the residue of a filter as a product.
    # Restore only a prior subject from the same conversation, never another user.
    if (
        previous
        and not state.get("shortlisted_ids")
        and colours(previous)
        and not shade_subject(previous)
    ):
        state = dict(state)
        previous = ""
        state.pop("last_query", None)
        state.pop("search_max", None)
        for historic in reversed(state.get("search_history", [])):
            prior, _, ceiling, _ = parse(historic)
            if shade_subject(prior):
                previous = prior
                state.update(last_search=prior, last_query=historic, search_max=ceiling)
                break
    audience = re.fullmatch(
        r"(?:(?:show me |only |just |for |make it |i want |i need )+)?(men|women|boys|girls|kids|children|adults)(?: only| please)?",
        q,
    )
    if audience:
        if not previous:
            return Decision("clarify", reply="Which item are you looking for?", cause="AMBIGUOUS")
        base, low, high, size = parse(state.get("last_query") or previous)
        base = re.sub(r"\b(?:men|women|boys|girls|kids|children|adults)\b", "", base)
        return Decision(
            "search",
            constrained(
                " ".join((audience[1] + " " + base).split()),
                low,
                high if high is not None else state.get("search_max"),
                size,
            ),
        )
    ids = state.get("shortlisted_ids", [])
    topic = state.get("action_subject") or previous
    offered = state.get("offer_search") or state.get("action_subject")
    if offered and re.fullmatch(
        r"(?:(?:so|then|yes|yeah|okay|ok|sure|please|can you|can u|could you)[, ]+)*"
        r"(?:yes|sure|ok(?:ay)?|go ahead|(?:get|show|find|bring|suggest|recommend|give)(?: me| us)?"
        r"(?: some| a few| them| those| one| it| the)?(?: options| choices| listings| results)?)(?: please)?",
        q,
    ):
        if (
            boundary(offered)
            or not parse(offered)[0]
            or len(offered) > 110
            or "://" in offered
            or "@" in offered
        ):
            return CLARIFY
        return Decision("search", offered)
    action = action_request(q)
    if action:
        verb, beneficiary, obj = action.groups()
        reference = obj in {
            "one",
            "it",
            "this",
            "that",
            "same",
            "same one",
            "this one",
            "that one",
            "these",
            "those",
        }
        if verb in {"buy", "purchase", "order"}:
            if (
                beneficiary
                and not reference
                and not re.match(r"(?:selected|first|second|third|last)\b", obj)
            ):
                subject = parse(obj)[0]
                if not subject or boundary(obj):
                    return ORDER
                return Decision(
                    "order",
                    query=obj,
                    subject=subject,
                    cause="TOOL_MISSING",
                    reply=f"I can't place orders or take payments. Would you like me to look for {subject} options you can order yourself?",
                )
        elif not re.match(
            r"(?:it |them |that |this |one |sure\b|changes?\b|payment\b|an? order\b)", obj
        ) and not POLICY.search(q):
            if reference and not topic:
                return Decision(
                    "clarify", reply="What would you like me to help with?", cause="AMBIGUOUS"
                )
            subject = topic if reference else obj
            question = f"Can you {verb} a {subject}?" if reference else text
            return Decision(
                "scope",
                cause="OUT_OF_SCOPE",
                review_question=question,
                subject=subject,
                reply=f"I can't {verb} that myself. I can help you find {subject} options to buy.",
            )

    if re.fullmatch(
        r"(?:go back|back|return)(?: to)? (?:the )?(?:previous|earlier|last|original) (?:search|results|options|list)",
        q,
    ):
        history = state.get("search_history", [])
        return Decision("search", history[-1]) if history else CLARIFY
    _, floor, _, _ = parse(state.get("last_query") or previous)
    minimum = f" from {floor:,} rupees" if floor is not None else ""
    if re.fullmatch(
        r"(?:what (?:was|is) my budget|what (?:was|am) i (?:looking|shopping) for|what did i (?:search|ask) for)",
        q,
    ):
        if not previous:
            return CLARIFY
        upper = state.get("search_max")
        budget = f" with a limit of {upper:,} rupees" if upper is not None else ""
        return Decision("recall", reply=f"Your last search was for {previous}{minimum}{budget}.")
    if re.fullmatch(
        r"(?:(?:can you |can u )?remind me )?(?:what (?:am i|was i|are we) (?:shopping for|looking for|buying)|what (?:is|was) (?:my )?(?:current )?(?:search|budget)|what did i want)(?: now| right now| again)?",
        q,
    ):
        if not previous:
            return CLARIFY
        ceiling = state.get("search_max")
        limit = f" up to {ceiling:,} rupees" if ceiling is not None else ""
        return Decision("recall", reply=f"You're shopping for {previous}{minimum}{limit}.")
    pos = POSITION.search(q)
    position = None
    if pos and ids and not re.search(r"\b(?:show|find|search) (?:me )?(?:the )?first\b", q):
        w = pos[1]
        position = ORDINAL[w] if w in ORDINAL else int(w[0]) - 1
        if position >= len(ids):
            return CLARIFY
        selected = ids[position]
    if re.search(
        r"\b(?:buy|order|purchase|checkout|pay for) (?:me )?(?:the )?(?:same|selected|chosen|this|that|it|first|second|third|fourth|last)\b",
        q,
    ):
        return Decision("checkout", position=position) if selected else ORDER
    if re.search(
        r"\b(?:place .{0,24}order|order for me|order (?:abhi )?place kar\w*|order karo|order (?:this|it|the|a|my)|checkout now|buy .{0,50}for me|buy it now|complete (?:my |the )?purchase)\b",
        q,
    ):
        if not selected or not (REF.search(q) or pos):
            return ORDER
        return Decision("checkout", position=position)
    from core.item_features import overview

    if overview(text) is not None and not POLICY.search(q):
        return Decision("item", position=position) if selected else CLARIFY
    from core.agent_harness import _has_live_planner_key, plan_turn_with_llm

    # Plan ordinary turns before the offline parser. Consent, prohibited actions,
    # and payment refusals are handled before any model call.
    if _has_live_planner_key() and not state.get("pending_subject"):
        plan = await plan_turn_with_llm(text, state, selected, session_id)
        if plan is not None:
            # A mixed price/policy request must consult both sources. Attribute
            # searches (such as waterproof products) may still use the catalog.
            if POLICY.search(q) and plan.kind in {"item", "advice", "scope", "clarify"}:
                return Decision(
                    "policy", position=position if position is not None else plan.position
                )
            if position is not None and plan.kind in {"item", "policy"}:
                return Decision(plan.kind, position=position)
            if plan.kind != "clarify" or not SHOP.match(q):
                return plan
        # Give explicit searches the local parser when the live planner abstains.
        # Never pass a failed planner turn through a second, context-free model.
        session_id = None

    if re.search(
        r"\b(?:payment options|pay on delivery|ways to pay|can i pay|payment policy)\b", q
    ):
        return Decision("policy", position=position)
    # A store service question needs approved evidence, even without a policy keyword.
    if re.search(
        r"\b(?:does (?:the |this |your )?(?:store|seller|shop)|do you|can (?:the |this |your )?(?:store|seller|shop)) (?:(?:allow|support|accept|arrange|recycle)\s+\S+|(?:offer|provide|include)\s+.{0,70}?\b(?:services?|alterations?|tailoring|customi[sz]ation|personalisation|engraving|monogramming|installation|recycling|price matching|financing|reservations?)\b)",
        q,
    ) and not re.search(r"\b(?:under|below|price|stock|available|discount|coupon)\b", q):
        return Decision("policy", position=position)
    if POLICY.search(q):
        if SHOP.search(q) and {m[0] for m in POLICY.finditer(q)} == {"waterproof"}:
            return Decision("search", text)
        return Decision("policy", position=position)
    if (
        re.search(r"\bcompare\b.*\b(?:here|these|them|shown|shortlist|out of)\b", q)
        and len(ids) < 2
    ):
        return Decision(
            "clarify",
            reply="I need at least two listings to compare. Which items should I look for?",
            cause="AMBIGUOUS",
        )
    if re.fullmatch(
        r"(?:please )?compare(?: them| these| those| all| both| these products| the options)?", q
    ) or (
        len(ids) > 1
        and not re.search(r"\b(?:under|below|above|over|between|budget|new search)\b", q)
        and (
            (
                re.search(r"\bcompare\b", q)
                and not re.search(r"\bcompare\s+\w+\s+(?:and|vs\.?|versus)\s+\w+", q)
            )
            or re.search(
                r"\b(?:which (?:one|bag|shoe|item|product|option)?\s*(?:is|should|would)|pick|choose|suggest|recommend|get me|give me)\b.{0,40}\b(?:best|top|better|cheapest|most affordable)\b.{0,40}\b(?:here|these|those|them|out of|from (?:here|these|them|this)|among|option|one|list)\b",
                q,
            )
            or re.search(
                r"\b(?:best|top|cheapest|most affordable)\s+(?:one|option|pick|choice|bag|shoe|item|product)\s+(?:here|out of (?:it|these|them|this)|from (?:here|these|them)|among (?:these|them))\b",
                q,
            )
        )
    ):
        return Decision("compare") if len(ids) > 1 else CLARIFY
    if re.fullmatch(
        r"(?:(?:how (?:do|should|can) i|help me) (?:choose|pick|decide between)|what should i look for in) (?:one|these|those|them|it|this|that)",
        q,
    ):
        return Decision("advice") if previous else CLARIFY
    # Preferences are not product terms. Bind same-subject refinements by
    # normalized words (including singular/plural), not literal substring.
    phrase, lo, hi, fit = parse(q)
    quality = re.search(
        r"\b(?:branded|brand[- ]name|premium|high[- ]end|(?:good|better|high|top|best)[- ]quality|luxury)\b",
        q,
    )
    if (
        (quality or (previous and (lo is not None or hi is not None) and not colours(q)))
        and not advice(q)
        and not re.search(
            r"\b(?:what is|why|how to|help|explain|compare|details|price of|buy this|order|website|someone|make me)\b",
            q,
        )
    ):

        def clean(value):
            return " ".join(
                re.sub(
                    r"\b(?:branded|brand[- ]name|premium|high[- ]end|luxury|high|better|quality|ones?|version|same|these|those|them|instead|now|make|it|different|just|please|u)\b",
                    " ",
                    value,
                ).split()
            )

        new = clean(phrase)
        old = clean(previous)
        current = words(without_colours(new))
        prior = words(without_colours(old))
        related = bool(
            prior
            and (
                not current
                or prior <= current
                or current <= prior
                or ("one" in q.split() and not SHOP.search(q))
            )
        )
        if related or quality:
            if related:
                _, old_lo, old_hi, old_size = parse(state.get("last_query") or previous)
                old_hi = state.get("search_max", old_hi)
                if lo is None:
                    lo = old_lo
                if hi is None:
                    hi = old_hi
                fit = fit or old_size
                if not current or current < prior:
                    new = " ".join(colours(new) + [without_colours(old)])
                if not colours(new) and colours(old):
                    new = " ".join(colours(old) + [new])
            if not without_colours(new):
                return CLARIFY
            if lo is not None and hi is not None and lo > hi:
                return Decision(
                    "clarify",
                    reply="That conflicts with the earlier budget. What price range should I use?",
                    cause="AMBIGUOUS",
                )
            if len(colours(new)) <= 1 and not re.search(r"\b(?:not|except|avoid|without|no)\b", q):
                branded = bool(re.search(r"\b(?:branded|brand[- ]name)\b", q)) or (
                    related and "branded" in previous.split()
                )
                premium = bool(quality or (related and state.get("premium")))
                label = ("branded " if branded else "premium " if premium else "") + new
                return Decision(
                    "search",
                    constrained(label, lo, hi, fit),
                    premium=premium,
                    more=bool(related and quality and not current and not branded),
                )
    # Resolve references before a general shopping verb can start a new search.
    if re.search(r"\bcolou?rs?\b", q) and not re.search(r"\b(?:payment|buy|order|refund)\b", q):
        rest = re.sub(
            r"\b(?:can|could|would|u|you|i|get|me|show|find|give|please|some|any|more|different|another|other|options?|choices?|ones?|in|colou?rs?|shades?|available|what|are|there|do|have|for|this|that|these|it|else|of|the|selected|one|same|is|does|come|which)\b",
            "",
            q,
        ).strip()
        if not rest:
            if (
                selected
                and REF.search(q)
                and not re.search(r"\b(?:more options|different ones)\b", q)
            ):
                return Decision("item", position=position)
            if not previous:
                return CLARIFY
            return Decision(
                "search",
                state.get("last_query")
                or (
                    previous + (f" up to {state['search_max']}" if state.get("search_max") else "")
                ),
                more=True,
                premium=bool(state.get("premium")),
                colours=True,
            )
    # Bind a shade to the active subject in the offline parser.
    shades = colours(q)
    if (
        shades
        and not advice(q)
        and not re.search(
            r"\b(?:price|cost|how much|buy this|order|payment|details|compare|which|why|who)\b", q
        )
    ):
        subject, lo, hi, fit = parse(q)
        base = shade_subject(subject)
        if len(shades) > 1 or re.search(
            r"\b(?:not|except|avoid|without|no)\s+(?:in )?" + re.escape(shades[0]) + r"\b", q
        ):
            pending = re.sub(r"\b(?:or|not|except|avoid|without|no)\b", "", base).strip()
            return Decision(
                "clarify",
                query=constrained(pending, lo, hi, fit) if pending else "",
                reply="Which single colour should I look for?",
                cause="AMBIGUOUS",
            )
        if previous and words(base) and words(base) <= words(without_colours(previous)):
            base = ""
        if (
            previous
            and base
            and not words(base).intersection(words(previous))
            and re.search(
                r"\b(?:filter|sort out|narrow down|shortlist|out of these|among these|from those)\b",
                q,
            )
        ):
            # A qualifier we cannot safely bind is not a new product name.
            return Decision(
                "clarify",
                reply=f"Which item should I look for in {shades[0]}? Please include the item name.",
                cause="AMBIGUOUS",
            )
        if not base:
            prior = state.get("pending_subject") or state.get("last_query") or previous
            if not prior:
                return Decision(
                    "clarify",
                    query=constrained(shades[0], lo, hi, fit),
                    reply=f"What item should I look for in {shades[0]}?",
                    cause="AMBIGUOUS",
                )
            old, lower, upper, old_fit = parse(prior)
            base = without_colours(old)
            if not base:
                return CLARIFY
            if hi is None:
                hi = (
                    upper
                    if upper is not None or state.get("pending_subject")
                    else state.get("search_max")
                )
            if lo is None:
                lo = lower
            if lo is not None and hi is not None and lo > hi:
                return CLARIFY
            return Decision(
                "search",
                constrained(f"{shades[0]} {base}", lo, hi, fit or old_fit),
                premium="premium" in base.split(),
            )
        if (
            SHOP.search(q) or COLOUR_LABEL.search(q) or q.startswith(shades[0] + " ")
        ) and not re.search(
            r"\b(?:explain|solve|teach|what is|how to|how do|can i|help|someone|website|story)\b", q
        ):
            if previous and words(without_colours(previous)) == words(base):
                _, lower, upper, old_fit = parse(state.get("last_query") or previous)
                if hi is None:
                    hi = state.get("search_max", upper)
                if lo is None:
                    lo = lower
                fit = fit or old_fit
            return Decision(
                "search",
                constrained(f"{shades[0]} {base}", lo, hi, fit),
                premium="premium" in base.split(),
            )
    if not selected and re.fullmatch(
        r"(?:give me the |show me the )?purchase link for (?!this|that|it\b|the selected).+", q
    ):
        return Decision("search", text)
    if not shades and state.get("pending_subject") and not advice(q):
        prior, lower, upper, old_fit = parse(state["pending_subject"])
        subject, lo, hi, fit = parse(q)
        if (
            colours(prior)
            and subject
            and not without_colours(prior)
            and len(subject.split()) <= 4
            and not REF.search(q)
        ):
            return Decision(
                "search",
                constrained(
                    f"{prior} {subject}",
                    lo if lo is not None else lower,
                    hi if hi is not None else upper,
                    fit or old_fit,
                ),
            )
    if (
        selected
        and not re.search(r"\b(?:premium|under|below|budget|higher quality|size \d+)\b", q)
        and (
            position is not None
            or REF.search(q)
            or re.fullmatch(
                r"(?:price|how much|details|tell me more|more details|what sizes|ingredients|specs|buy link|purchase link)",
                q,
            )
        )
        and not re.search(r"\b(?:find|search|show|other|similar|cheaper|instead|alternatives)\b", q)
    ):
        return Decision("item", position=position)
    if (
        REF.search(q)
        and not selected
        and re.search(r"\b(?:selected|chosen|my pick|its price|buy it|tell me more|this one)\b", q)
    ):
        return CLARIFY
    if re.fullmatch(
        r"(?:(?:can|could|would|will) (?:you|u) )?(?:please )?(?:(?:get|give|show|find|suggest|recommend|bring|send|i want|i need|do you have|are there)(?: me| us)? )?(?:a few |some |any |the )?(?:more(?: like (?:this|that|these))?|other|another|next|different|similar|alternatives?|anything else|something else|what else)(?: (?:options?|choices?|results?|items?|products?|ones?|alternatives?|page|batch|suggestions?))?(?: for (?:me|us))?(?: please)?",
        q,
    ):
        original = state.get("last_query") or previous
        if not original:
            return CLARIFY
        return Decision("search", original, more=True, premium=bool(state.get("premium")))
    phrase, lo, hi, size = parse(q)
    # A modifier changes the active search. Keep constraints separate from the product.
    premium = bool(re.search(r"\b(?:premium|high[- ]end|higher quality|top quality|luxury)\b", q))
    qualifier = re.sub(
        r"\b(?:premium|high[- ]end|higher quality|top quality|luxury|ones?|version|better|quality|same|instead|now|make|it|those|these|them|show|different)\b",
        " ",
        phrase,
    )
    qualifier = " ".join(qualifier.split())
    reference = bool(
        re.search(
            r"\b(?:ones?|versions?)(?:$| (?:under|below|up to|for|in|with|size|please)\b)|\b(?:same|these|those|them)\b",
            q,
        )
    )
    if (
        reference
        or (premium and not qualifier)
        or (not phrase and (size or hi is not None or lo is not None))
    ) and not advice(q):
        if not previous:
            return CLARIFY
        prior = state.get("last_query") or previous
        _, old_low, old_high, old_size = parse(prior)
        old_high = state.get("search_max", old_high)
        wants_alternative = premium
        if not premium and not re.search(r"\b(?:cheap\w*|budget|basic|regular)\b", q):
            premium = bool(state.get("premium"))
        subject = re.sub(r"\bpremium\b", "", previous).strip()
        if qualifier and qualifier not in subject:
            subject = f"{qualifier} {subject}"
        low = lo if lo is not None else old_low
        high = hi if hi is not None else old_high
        if hi is None and "cheaper" in q and state.get("lowest_price"):
            high = int(state["lowest_price"]) - 1
        if low is not None and high is not None and low > high:
            return CLARIFY
        query = ("premium " if premium else "") + subject
        if size or old_size:
            query += f" size {size or old_size}"
        if low is not None:
            query += f" at least {low}"
        if high is not None:
            query += f" up to {high}"
        return Decision("search", query, premium=premium, more=wants_alternative)
    if (
        previous
        and not re.search(
            r"\b(?:why|who|when|where|how do|weather|sports|news|capital|joke|movies|history|website|recipe)\b",
            q,
        )
        and (
            not phrase
            or re.search(
                r"^(?:only |cheaper\b|what about |how about |in |same |and |now under |make it |instead |show me cheaper)|\bones\b",
                q,
            )
        )
    ):
        qualifier = re.sub(r"^(?:what about|how about|make it|show me|now|same|and)\s+", "", q)
        qualifier = re.sub(r"\b(?:ones|instead|alternatives|cheaper)\b", "", qualifier).strip()
        if "cheaper" in q and hi is None and state.get("lowest_price"):
            qualifier += f" under {state['lowest_price']}"
        if hi is None and lo is None and state.get("search_max") and "cheaper" not in q:
            qualifier += f" up to {state['search_max']}"
        if qualifier:
            return Decision("search", f"{previous} {qualifier}")
    if not phrase:
        return CLARIFY
    if re.search(r"\b(?:where can i buy|buy link|purchase link|checkout link)\b", q) and selected:
        return Decision("item")
    if re.search(r"\b(?:place|submit|complete|process) (?:an? |the |my )?order\b", q):
        return ORDER
    if advice(q) and re.search(
        r"\b(?:choose|decide|should i buy|buying guide|before buying|what to look for)\b", q
    ):
        return Decision("advice")
    if re.search(
        r"^(?:i want|i need|show me|find me) (?:to |help\b|how to |someone to )", q
    ) and not re.search(r"\b(?:buy|shop|purchase|find|get)\b", q):
        return await classify_uncertain(text, session_id) if session_id is not None else CLARIFY
    from core.search_rules import clean_search

    if (
        extract(text).kind in {"exact", "ambiguous"}
        and not boundary(text)
        and not advice(q)
        and not re.search(
            r"\b(?:order|make|cook|pay|purchase|send|cancel|how|why|who|what|can i|is it)\b", q
        )
    ):
        subject = parse(clean_search(text))[0]
        if subject and len(subject.split()) <= 8:
            return Decision("search", text)
    if (
        SHOP.search(q) or re.search(r"\b(?:purchase link for|compare .+ and)\b", q)
    ) and not re.search(
        r"\b(?:build|create|develop|program|write|code|design|make|explain|teach|website|story|joke|recipe|solve|calculate|translate|weather|what is the capital|find out who|tell me who)\b|^who\b",
        q,
    ):
        if previous and lo is None and hi is None and state.get("search_max") is not None:
            if words(previous) <= words(phrase):
                return Decision("search", f"{text} up to {state['search_max']}")
        return Decision("search", text, premium=premium)
    if advice(q) and re.search(
        r"\b(?:shopping|buying|choose|better|compare|vs|versus|worth|unit price|bulk|buy|purchase|value for money)\b",
        q,
    ):
        return Decision("advice")
    if (
        selected
        and re.search(r"^(?:can|is|does|will|do|when|how|where)\b", q)
        and re.search(r"\b(?:seller|store|you|they)\b", q)
    ):
        return Decision("policy")
    return await classify_uncertain(text, session_id) if session_id is not None else CLARIFY


def planned_calls(decision, text, selected, shortlist):
    """Only server code binds item IDs, allowed tools and numeric constraints."""
    from gateway.interface import LLMToolCall

    def tool(name, **args):
        return LLMToolCall(id="tc_" + name, name=name, arguments=args)

    if decision.kind == "search":
        phrase, low, high, size = parse(decision.query)
        if not phrase or boundary(decision.query):
            return []
        filters = {"limit": 40 if decision.colours else 5}
        requested = colours(phrase)
        if len(requested) == 1:
            filters["colour"] = requested[0]
        if low is not None:
            filters["min_price_inr"] = low
        if high is not None:
            filters["max_price_inr"] = high
        if size.isdigit():
            filters["size_uk"] = int(size)
        return [tool("search_products", query=decision.query[:160], filters=filters)]
    if decision.kind == "policy":
        calls = [tool("check_policy", topic=text[:180])]
        if selected and re.search(r"\b(price|cost|stock|how much)\b", text, re.I):
            calls.append(tool("get_product", product_id=selected))
        return calls
    if decision.kind == "compare":
        return [tool("compare_products", product_ids=shortlist[:5])]
    if decision.kind == "handoff":
        return [tool("handoff_to_human", reason=text[:180])]
    if decision.kind in {"item", "checkout"} and selected:
        detail = decision.kind == "item" and not re.search(
            r"\b(price|how much|cost|buy|order|checkout|link|stock)\b", text, re.I
        )
        calls = [tool("get_product", product_id=selected, include_details=detail)]
        if decision.kind == "checkout":
            calls.append(
                tool(
                    "report_gap",
                    reason="TOOL_MISSING",
                    summary="Requested checkout for selected listing",
                )
            )
        return calls
    return []
