"""Dependency-free NLP for requirement-change detection: tokens, similarity, intent cues, amounts and dates."""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import date
from difflib import SequenceMatcher
from typing import Any

DUPLICATE = 0.80  # at or above: the phrase is already in scope
MATCH = 0.50  # at or above: the phrase refers to an existing feature

STOP = frozenset(
    "a an the and or of to in on for with by at from as is are was were be been being it its this that these those we our "
    "you your i my me us please can could would should will shall may might also just then so such into onto over under "
    "about more some any all each new existing current".split())
CANON = {"authentication": "login", "authenticate": "login", "signin": "login", "checkout": "payment", "pay": "payment",
         "billing": "payment", "txt": "sms"}
_TOKEN = re.compile(r"[a-z0-9]+")


# ------------------------------------------------------------------ tokens and similarity
def stem(word: str) -> str:
    rules = (("ies", "y"), ("sses", "ss"), ("xes", "x"), ("ches", "ch"), ("shes", "sh"), ("ing", ""), ("ed", ""), ("s", ""))
    for _ in range(2):
        for suffix, repl in rules:
            if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not (suffix == "s" and word.endswith("ss")):
                word = word[: -len(suffix)] + repl
                break
        else:
            break
    return word[:-1] if len(word) > 4 and word.endswith("e") else word


def tokens(text: str) -> list[str]:
    out = []
    for raw in _TOKEN.findall((text or "").lower()):
        if raw in STOP or (len(raw) < 2 and not raw.isdigit()):
            continue
        word = stem(CANON.get(raw, raw))
        out.append(CANON.get(word, word))
    return out


def norm(text: str) -> str:
    return " ".join(tokens(text))


def _idf(docs: list[list[str]]) -> dict[str, float]:
    df = Counter(t for doc in docs for t in set(doc))
    return {t: math.log((len(docs) + 1) / (c + 1)) + 1 for t, c in df.items()}


def similarity(a: str, b: str, idf: dict[str, float] | None = None) -> float:
    """0..1 blend of TF-IDF cosine, Jaccard, character-level fuzziness and containment."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    inter = sa & sb
    fuzzy = SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    if not inter:
        return round(fuzzy * 0.5, 3)
    weight = (lambda t: idf.get(t, 1.0)) if idf else (lambda t: 1.0)
    cosine = sum(weight(t) ** 2 for t in inter) / (
        math.sqrt(sum(weight(t) ** 2 for t in sa)) * math.sqrt(sum(weight(t) ** 2 for t in sb)))
    jaccard = len(inter) / len(sa | sb)
    blended = 0.5 * cosine + 0.3 * jaccard + 0.2 * fuzzy
    if inter == sa or inter == sb:  # one phrase fully contains the other
        small, big = min(len(sa), len(sb)), max(len(sa), len(sb))
        blended = max(blended, (small / big) ** 0.3 * (1.0 if small >= 2 else 0.75))
    return round(blended, 3)


def best_match(phrase: str, names: list[str]) -> tuple[str | None, float]:
    if not names:
        return None, 0.0
    idf = _idf([tokens(n) for n in names] + [tokens(phrase)])
    score, name = max((similarity(phrase, n, idf), n) for n in names)
    return (name, score) if score > 0 else (None, 0.0)


# ------------------------------------------------------------------ complexity and integration heuristics
_HIGH = ("ai", "ml", "machine learning", "recommend", "real-time", "real time", "realtime", "video", "stream", "blockchain",
         "encrypt", "compliance", "forecast", "predict", "chatbot", "voice", "ocr", "fraud", "multi-tenant", "multi tenant",
         "migration", "geofenc", "e-kyc", "ekyc")
_LOW = ("button", "label", "text", "colour", "color", "logo", "banner", "tooltip", "icon", "link", "footer", "header",
        "theme", "dark mode", "sort", "filter", "export", "csv", "rename", "tweak", "field", "tag", "badge", "wording",
        "copy", "typo")
_BIG_NOUN = re.compile(r"\b(system|module|platform|engine|portal|workflow|dashboard|management)\b", re.I)
VENDORS = frozenset("stripe razorpay paypal paytm phonepe upi twilio whatsapp sendgrid mailchimp firebase aws azure gcp "
                    "salesforce sap tally zoho slack jira hubspot shopify woocommerce cibil aadhaar digilocker msg91 "
                    "gupshup zapier oauth ldap sso erp crm".split())
_INTEGRATION = re.compile(r"\b(integrat\w*|apis?|webhooks?|sdk|third[- ]party|sync\w* with|connect\w* (?:to|with))\b", re.I)
LEVELS = ["low", "medium", "high"]


def guess_complexity(phrase: str) -> str:
    p = phrase.lower()
    if any(re.search(r"\b" + re.escape(w), p) for w in _HIGH):
        return "high"
    if any(re.search(r"\b" + re.escape(w) + r"\b", p) for w in _LOW) and not _BIG_NOUN.search(p):
        return "low"
    return "medium"


def bump(level: str, steps: int = 1) -> str:
    index = LEVELS.index(level if level in LEVELS else "medium") + steps
    return LEVELS[max(0, min(len(LEVELS) - 1, index))]


def looks_like_integration(phrase: str) -> bool:
    return bool(_INTEGRATION.search(phrase)) or any(t in VENDORS for t in _TOKEN.findall(phrase.lower()))


# ------------------------------------------------------------------ text splitting and cleaning
_BREAK = re.compile(r"(?<=[.!?;])(?<!Rs\.)(?<!e\.g\.)(?<!i\.e\.)(?<!etc\.)\s+(?=[A-Za-z0-9₹])")
_CUE_SPLIT = re.compile(r"\s+(?:and|but|also|then|plus)\s+(?=(?:please\s+)?(?:remove|delete|drop|add|include|integrate|"
                        r"replace|change|switch|update|modify|improve|enhance|extend|upgrade)\b)", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•–·>]|\(?\d{1,2}[.)])\s+")


def clauses(text: str) -> list[str]:
    out: list[str] = []
    for raw in re.split(r"[\r\n]+", text or ""):
        line = _BULLET.sub("", raw).strip()
        for sentence in _BREAK.split(line) if line else []:
            out += [p.strip() for p in _CUE_SPLIT.split(sentence) if p.strip()]
    return out


_ARTICLE = re.compile(r"^(?:the|a|an|some|another|more|our|your|any|this|that|these|those|new|additional|extra)\s+", re.I)
_LEAD = re.compile(r"^(?:to\s+|also\s+|please\s+|the ability to\s+|ability to\s+|an option to\s+|option to\s+|support for\s+|"
                   r"a feature (?:for|to|that)\s+|feature (?:for|to)\s+)+", re.I)
_TRAIL_CTX = re.compile(r"\s+(?:to|in|into|on|for)\s+(?:the|our|this|your)\s+(?:app|application|system|portal|platform|"
                        r"website|site|product|project|solution|scope|release|build)\b.*$", re.I)
_TRAIL_FILL = re.compile(r"\s+(?:as well|too|also|asap|please|soon|if possible|as soon as possible)\b.*$", re.I)
_TRAIL_KIND = re.compile(r"\s+(?:feature|functionality|module|option|capability)s?$", re.I)


def clean_obj(text: str) -> str:
    s = re.sub(r"[?!.]+$", "", (text or "").strip())
    for _ in range(3):
        s = _ARTICLE.sub("", _LEAD.sub("", s))
    s = _TRAIL_FILL.sub("", _TRAIL_CTX.sub("", s))
    stripped = _TRAIL_KIND.sub("", s)
    return (stripped if tokens(stripped) else s).strip(" ,;:-")[:600]


_TRAIL_PREP = re.compile(r"\s+(?:on|in|for|of|within|across)\s+.+$", re.I)


def split_items(obj: str) -> list[tuple[str, bool]]:
    """Split a list of requests into (text, is_sub_item); sub-items hang off a head such as 'X with A, B and C'."""
    head_match = re.match(r"(?P<head>.+?)\s+(?:with|including|includes|that has|having|containing|featuring|such as)\s+"
                          r"(?P<tail>.+)", obj, re.I)
    tail = head_match["tail"] if head_match else obj
    parts: list[str] = []
    for piece in (p.strip() for p in re.split(r",|;|\s+and\s+|\s*&\s*|\s+plus\s+", tail) if p.strip()):
        if parts and len(tokens(piece)) <= 1 and len(tokens(parts[-1])) >= 3:
            parts[-1] += " and " + piece
        else:
            parts.append(piece)
    if head_match and len(parts) >= 2:
        return [(head_match["head"], False), *[(p, True) for p in parts]]
    if head_match:
        return [(obj, False)]
    shared = _TRAIL_PREP.search(parts[-1]) if len(parts) >= 2 else None
    if shared and all(len(tokens(p)) <= 2 and not _TRAIL_PREP.search(p) for p in parts[:-1]):
        parts[:-1] = [f"{p}{shared.group(0)}" for p in parts[:-1]]
    return [(p, False) for p in parts]


# ------------------------------------------------------------------ intent
_CONSTRAINT = re.compile(r"\b(budget|deadline|timeline|delivery|launch|go[- ]?live|date|price|cost|schedule|release)\b", re.I)
_REPL_FROM = re.compile(r"\b(?:change|switch|move|migrate|replace)\s+(?:the\s+|our\s+)?(?P<what>.+?)\s+from\s+(?P<old>.+?)"
                        r"\s+(?:to|with)\s+(?P<new>.+)$", re.I)
_REPL_WITH = re.compile(r"\b(?:replace|swap|substitute)\s+(?:the\s+|our\s+)?(?P<old>.+?)\s+(?:with|by|for)\s+(?P<new>.+)$", re.I)
_INSTEAD = re.compile(r"\b(?:use|using|go with|prefer|choose)\s+(?P<new>.+?)\s+instead of\s+(?P<old>.+)$", re.I)
_REPL_TO = re.compile(r"\b(?:change|switch|move|migrate)\s+(?:the\s+|our\s+)?(?P<old>.+?)\s+(?:to|into)\s+(?P<new>.+)$", re.I)
_REMOVE = re.compile(r"\b(remove|delete|drop|discard|scrap|exclude|descope|de-scope|take out|get rid of|cancel|skip|"
                     r"no longer (?:need|want|require)|(?:do not|don't|dont|doesn't|does not) (?:need|want|require))\b", re.I)
_REMOVE_AFTER = re.compile(r"\s+(?:is|are|will be)?\s*(?:not needed|not required|out of scope|no longer needed|not necessary)\b", re.I)
_MODIFY = re.compile(r"\b(update|modify|improve|enhance|extend|expand|upgrade|rework|redesign|revamp|overhaul|"
                     r"customi[sz]e|tweak|adjust|refine|alter|change)\b", re.I)
_ADD_STRONG = re.compile(r"\b(add|include|integrate|introduce|implement|build|create|develop|incorporate|attach|embed|"
                         r"bring in|onboard)\b", re.I)
_ADD_WEAK = re.compile(r"(?:\b(?:need|needs|want|wants|require|requires|wish|provide|enable|support|allow|offer)\b|"
                       r"(?:\bwould|'d)\s+(?:also\s+)?like\b)", re.I)
_CLAUSE_CUT = re.compile(r",\s*(?:we|they|it|i|you|as|because|since|but|so)\b", re.I)
_CUE_AGAIN = re.compile(r"\s*(?:to\s+|also\s+|please\s+)*(?:add|include|integrate|introduce|implement|build|create|develop|"
                        r"incorporate|need|want|require|have|get)\b", re.I)
_BIG_REWRITE = re.compile(r"\b(redesign|rework|revamp|overhaul|rewrite|rebuild)\b", re.I)


def _after(clause: str, match: re.Match) -> str:
    obj = clause[match.end():]
    for _ in range(3):
        again = _CUE_AGAIN.match(obj)
        if not again:
            break
        obj = obj[again.end():]
    return _CLAUSE_CUT.split(obj, maxsplit=1)[0]


def classify(clause: str) -> dict[str, Any] | None:
    c = clause.strip()
    for rx in (_REPL_FROM, _REPL_WITH, _INSTEAD, _REPL_TO):
        m = rx.search(c)
        if m:
            g = m.groupdict()
            if not _CONSTRAINT.search(g.get("old") or "") and not _CONSTRAINT.search(g.get("what") or ""):
                return {"intent": "REPLACE", "what": clean_obj(g.get("what") or ""), "old": clean_obj(g["old"]),
                        "new": clean_obj(g["new"]), "strong": True}
    after = _REMOVE_AFTER.search(c)
    if after and not _REMOVE.search(c):
        return {"intent": "REMOVE", "obj": clean_obj(c[:after.start()]), "strong": True}
    cues = [(m.start(), rank, name, m) for rank, (name, rx) in enumerate(
        (("REMOVE", _REMOVE), ("ADD", _ADD_STRONG), ("MODIFY", _MODIFY))) if (m := rx.search(c))]
    if cues:
        _, _, intent, m = min(cues, key=lambda t: (t[0], t[1]))
        obj = _after(c, m)
        detail = ""
        if intent == "MODIFY":
            split = re.split(r"\s+(?:to|so|by|with|for|such|in order)\b", obj, maxsplit=1, flags=re.I)
            obj, detail = split[0], (split[1] if len(split) > 1 else "")
        return {"intent": intent, "obj": clean_obj(obj), "detail": detail.strip(), "strong": True,
                "big": bool(_BIG_REWRITE.search(m.group(0)))}
    weak = _ADD_WEAK.search(c)
    if weak:
        return {"intent": "ADD", "obj": clean_obj(_after(c, weak)), "strong": False}
    return None


# ------------------------------------------------------------------ amounts and dates
_UNIT = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "k": 1e3,
         "thousand": 1e3, "million": 1e6}
_MONEY = re.compile(r"(?:(?:₹|\brs\.?|\binr)\s*(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr|k|thousand|million)?)|"
                    r"(?:(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr|k|thousand|million)\b)", re.I)
_BUDGET_CTX = re.compile(r"\b(budget|spend|afford|investment|funds?|allocat\w+|ceiling)\b", re.I)
_RAISE = re.compile(r"\b(increase|raise|add|extra|additional|top[- ]?up|bump|hike|enhance)\w*\b", re.I)
_CUT = re.compile(r"\b(reduce|cut|lower|decrease|trim|slash|drop)\w*\b", re.I)
_BY_AMOUNT = re.compile(r"\bby\s+(?:about\s+|around\s+)?(?:₹|rs\.?|inr)?\s*\d", re.I)
_NUM_WORD = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15}
_DUR = re.compile(r"\b(\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen)\s*(?:-\s*)?"
                  r"(day|week|month)s?\b", re.I)
_EARLIER = re.compile(r"\b(earlier|sooner|ahead|prepone|pre-pone|advance|bring (?:it )?forward|shorten|faster|quicker|"
                      r"expedite|speed up)\b", re.I)
_LATER = re.compile(r"\b(later|delay|postpone|extend|extension|push(?:ed)?(?: back)?|defer|slip|more time|additional time|"
                    r"extra time)\b", re.I)
_DEADLINE_CTX = re.compile(r"\b(deadline|deliver\w*|launch|go[- ]?live|release|due|timeline|ready|complet\w+|finish\w*|"
                           r"handover|hand over|need it|want it|have it)\b", re.I)
_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"


def parse_money(text: str) -> dict[str, Any] | None:
    m = _MONEY.search(text)
    if not m or not (_BUDGET_CTX.search(text) or _BY_AMOUNT.search(text) and (_RAISE.search(text) or _CUT.search(text))):
        return None
    number, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    value = float(number.replace(",", "")) * _UNIT.get((unit or "").lower(), 1)
    if _BY_AMOUNT.search(text):
        if _CUT.search(text):
            return {"mode": "delta", "value": -value}
        if _RAISE.search(text):
            return {"mode": "delta", "value": value}
    return {"mode": "abs", "value": value}


def _find_date(text: str, today: date) -> date | None:
    try:
        if m := re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", text):
            year = int(m[3]) + (2000 if int(m[3]) < 100 else 0)
            return date(year, int(m[2]), int(m[1]))
        for rx, day_group, mon_group, year_group in ((rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}(?:,?\s+(\d{{4}}))?", 1, 2, 3),
                                                    (rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?", 2, 1, 3)):
            if m := re.search(rx, text, re.I):
                found = date(int(m[year_group]) if m[year_group] else today.year, _MONTHS[m[mon_group].lower()[:3]],
                             int(m[day_group]))
                return found if m[year_group] or found >= today else found.replace(year=found.year + 1)
    except ValueError:
        return None
    return None


def parse_timeline(text: str, today: date | None = None) -> dict[str, Any] | None:
    today = today or date.today()
    if not _DEADLINE_CTX.search(text):
        return None
    if found := _find_date(text, today):
        return {"mode": "date", "date": found.isoformat()}
    m = _DUR.search(text)
    if not m:
        return None
    count = float(_NUM_WORD.get(m.group(1).lower(), m.group(1)))
    span = int(round(count * {"day": 1, "week": 7, "month": 30}[m.group(2).lower()]))
    if _EARLIER.search(text):
        return {"mode": "shift", "days": -span}
    if _LATER.search(text):
        return {"mode": "shift", "days": span}
    return {"mode": "window", "days": span}


# ------------------------------------------------------------------ change detection signal
_STRONG = re.compile(r"\b(add|include|integrate|introduce|implement|incorporate|replace|remove|delete|drop|switch|upgrade|"
                     r"extend|redesign|rework|modify|change|improve|enhance|revamp|overhaul|tweak|adjust|customi[sz]e|"
                     r"instead of)\b|\bupdate\b.+\bto\s+(?:allow|support|include|handle|accept|add|enable)\b", re.I)
_WEAK = _ADD_WEAK
_MODAL = re.compile(r"\b(can we|could we|can you|could you|is it possible|would it be possible|one more thing|also|"
                    r"additionally|in addition|extra|another)\b", re.I)
_SCOPE_NOUN = re.compile(r"\b(feature|module|page|screen|report|dashboard|login|integration|api|app|portal|workflow|option|"
                         r"functionality|notification|payment|admin|role|search|export|import|upload|download|chat|map|sms|"
                         r"email|whatsapp|analytics|language|button|form|field|menu|filter|tab|invoice|coupon|loyalty|"
                         r"review|rating)s?\b", re.I)
_NEGATIVE = re.compile(r"\b(thanks|thank you|noted|received|looks good|sounds good|great|approved|got it|ok|okay|regards|"
                       r"status|eta|when will|any update|update on|meeting|call|payment (?:received|done|made))\b", re.I)
_QUESTION = re.compile(r"^\s*(when|what|where|how|why|who|which|is there|are there|do you|did you|have you)\b", re.I)


def signal(text: str, today: date | None = None) -> tuple[float, list[str]]:
    """Probability (0..1) that a client message asks for a scope, budget or timeline change, plus the reasons."""
    best, best_reasons = 0.0, []
    for clause in clauses(text) or [text]:
        weights: list[float] = []
        reasons: list[str] = []
        strong = bool(_STRONG.search(clause) or _REMOVE.search(clause) or _REMOVE_AFTER.search(clause))
        if strong:
            weights.append(0.55)
            reasons.append("change verb")
        elif _WEAK.search(clause):
            weights.append(0.30)
            reasons.append("request wording")
        hits = len(_MODAL.findall(clause))
        weights += [0.15] * min(hits, 2)
        if hits:
            reasons.append("polite request")
        if _SCOPE_NOUN.search(clause):
            weights.append(0.15)
            reasons.append("scope term")
        if parse_timeline(clause, today) or parse_money(clause):
            weights.append(0.5)
            reasons.append("budget or timeline change")
        prob = 1.0
        for w in weights:
            prob *= 1 - w
        prob = 1 - prob
        if not strong and _NEGATIVE.search(clause):
            prob *= 0.35
        if not strong and _QUESTION.search(clause):
            prob *= 0.5
        if len(tokens(clause)) < 3:
            prob *= 0.5
        if prob > best:
            best, best_reasons = prob, reasons
    return round(best, 3), best_reasons


# ------------------------------------------------------------------ main analysis
def _cap(name: str) -> str:
    return name[:1].upper() + name[1:]


def analyze(text: str, features: list[dict[str, Any]], integrations: list[str], *, mode: str = "incremental",
            today: date | None = None) -> dict[str, Any]:
    """Offline diff of free text against the approved scope: added / removed / modified items plus budget and timeline cues."""
    names = [f["name"] for f in features]
    level = {f["name"]: (f.get("complexity") or "medium").lower() for f in features}
    out: dict[str, Any] = {"added": [], "removed": [], "modified": [], "integrations_added": [], "integrations_removed": [],
                           "budget": None, "timeline": None, "warnings": [], "confidence": 0.0}
    scores: list[float] = []
    seen: set[str] = set()
    in_constraint = {"on": False}
    def modify(match: str, new_level: str, why: str, score: float) -> None:
        if not any(i["name"] == match for i in out["modified"]) and match not in {i["name"] for i in out["removed"]}:
            out["modified"].append({"name": match, "complexity": new_level, "was": level.get(match, "medium"), "why": why})
            scores.append(score)

    def add(phrase: str, clause: str, strong: bool) -> None:
        for raw, sub in split_items(phrase):
            name = clean_obj(raw)[:80]
            key = norm(name)
            if not key or key in seen or (in_constraint["on"] and _CONSTRAINT.search(name)):
                continue
            seen.add(key)
            if looks_like_integration(name):
                match, score = best_match(name, integrations)
                if score >= DUPLICATE:
                    out["warnings"].append(f'"{name}" is already integrated as "{match}".')
                else:
                    out["integrations_added"].append(_cap(name))
                    scores.append(0.6 if strong else 0.45)
                continue
            match, score = best_match(name, names)
            if match and score >= DUPLICATE:
                out["warnings"].append(f'"{name}" is already in scope as "{match}".')
            elif match and score >= MATCH:
                modify(match, level[match], f'Extends "{match}" ({score:.0%} match): "{clause[:120]}"', score)
            else:
                guess = bump(guess_complexity(name), -1) if sub else guess_complexity(name)
                out["added"].append({"name": _cap(name), "complexity": guess, "was": None,
                                     "why": f'New request, nothing similar in scope: "{clause[:120]}"'})
                scores.append(0.65 if strong else 0.45)

    def remove(phrase: str, clause: str) -> None:
        for raw, _ in split_items(phrase):
            name = clean_obj(raw)[:80]
            if not norm(name):
                continue
            match, score = best_match(name, names)
            i_match, i_score = best_match(name, integrations)
            if match and score >= MATCH and score >= i_score:
                if not any(i["name"] == match for i in out["removed"]):
                    out["removed"].append({"name": match, "complexity": level[match], "was": None,
                                           "why": f'Matched "{match}" ({score:.0%}): "{clause[:120]}"'})
                    scores.append(score)
            elif i_match and i_score >= MATCH:
                out["integrations_removed"].append(i_match)
                scores.append(i_score)
            else:
                out["warnings"].append(f'Could not find "{name}" in the approved scope.')

    def replace(old: str, new: str, what: str, clause: str) -> None:
        i_old, i_score = best_match(old, integrations)
        f_old, f_score = best_match(old, names)
        swap = (i_score >= MATCH and i_score >= f_score) or (
            f_score < MATCH and (looks_like_integration(old) or looks_like_integration(new)))
        if what and not swap:
            feature, score = best_match(what, names)
            if feature and score >= 0.45:
                modify(feature, level[feature], f'Replaces {old} with {new} in "{feature}": "{clause[:120]}"', score)
                return
        if swap:
            if i_old and i_score >= MATCH:
                out["integrations_removed"].append(i_old)
                scores.append(i_score)
            else:
                out["warnings"].append(f'Could not find "{old}" in the approved integrations.')
            out["integrations_added"].append(_cap(new))
            scores.append(0.6)
            return
        if f_old and f_score >= MATCH:
            out["removed"].append({"name": f_old, "complexity": level[f_old], "was": None,
                                   "why": f'Replaced by "{new}": "{clause[:120]}"'})
            scores.append(f_score)
        else:
            out["warnings"].append(f'Could not find "{old}" in the approved scope.')
        add(new, clause, True)

    for line in re.split(r"[\r\n]+", text or ""):
        bullet = bool(_BULLET.match(line))
        for clause in clauses(line):
            if money := parse_money(clause):
                out["budget"] = money
            if span := parse_timeline(clause, today):
                out["timeline"] = span
            in_constraint["on"] = bool(money or span)
            found = classify(clause)
            if found is None:
                if mode == "document" and bullet and 1 <= len(tokens(clause)) <= 8:
                    add(clause, clause, False)
                continue
            if found["intent"] == "ADD" and found["obj"]:
                add(found["obj"], clause, found["strong"])
            elif found["intent"] == "REMOVE" and found["obj"]:
                remove(found["obj"], clause)
            elif found["intent"] == "MODIFY" and found["obj"]:
                match, score = best_match(found["obj"], names)
                if match and score >= 0.45:
                    modify(match, bump(level[match]) if found.get("big") else level[match],
                           f'Changes "{match}" ({score:.0%} match): "{clause[:120]}"', score)
                elif norm(found["obj"]) and not _CONSTRAINT.search(found["obj"]):
                    add(found["obj"], clause, False)
            elif found["intent"] == "REPLACE":
                replace(found["old"], found["new"], found["what"], clause)
    out["confidence"] = round(sum(scores) / len(scores), 2) if scores else 0.0
    return out
