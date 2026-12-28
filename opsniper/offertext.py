"""What the text of an offer says: language, completeness and grading.

Used for eBay titles and descriptions (`offers.py`, display sniper). The phone app does the same for offers copied
from Cardmarket (`app/offertext.js`), with the same rules (`offer_rules.json`) and the same test cases
(`tests/offer_cases.json`): change the rules, never only one of the two programs.

`classify` answers three questions:
  language  "en", another language, "mixed" (two languages named) or None (the text says nothing about it)
  issues    why the offer is no price reference for a complete, genuine product (empty box, promo missing,
            opened, proxy, damaged ...); `hints` are only shown
  graded    grading company, grade and label ("BGS 10 Black Label"); "PSA 10 candidate" is not graded
"""
from __future__ import annotations

import html
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

RULES = json.loads(Path(__file__).with_name("offer_rules.json").read_text(encoding="utf-8"))
UMLAUTS = (("\u2019", "'"), ("\u2013", "-"), ("\u2014", "-"), ("ä", "ae"), ("ö", "oe"), ("ü", "ue"),
           ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss"))
KANA, HANGUL, HAN = (re.compile(p) for p in ("[\u3040-\u30ff]", "[\uac00-\ud7af]", "[\u4e00-\u9fff]"))


def _words(patterns: list[str]) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(patterns) + r")\b", re.ASCII)


LANGUAGES = [(r["id"], r["label"], _words(r["words"]), _words(r["case"]) if r.get("case") else None)
             for r in RULES["languages"]]
LANGUAGE_LABEL = {**{r["id"]: r["label"] for r in RULES["languages"]}, "mixed": "mehrere Sprachen genannt"}
NEGATED = [re.compile(p.replace("DEFECT", RULES["defect"]), re.ASCII) for p in RULES["negated"]]
ISSUES = [(r, _words(r["words"])) for r in RULES["issues"]]
GOOD = [(r, _words(r["words"])) for r in RULES["good"]]
ISSUE_LABEL = {**{r["id"]: r["label"] for r in RULES["issues"] + RULES["good"]},
               "condition": "Zustand schlechter als Near Mint"}

SEP = r"[\s:;,/\-+(\[#|]*"
NUMBER = RULES["grade_number"] + r"(?![0-9]|[.,][0-9]|(?:st|nd|rd|th|x)\b| ?%| ?€| ?eur\b| ?[-/] ?(?:10|9)\b| ?\?)"
AFTER = re.compile("^" + SEP + r"(?:" + RULES["grade_fill"] + r"\b" + SEP + r"){0,5}" + NUMBER, re.ASCII)
BEFORE = re.compile(r"(?:^|[^0-9a-z.,\-])((?:(?:grade|note|gem|mint|mt|pristine|label|score)[\s:\-]*)?)" + RULES["grade_number"]
                    + r"[\s\-/]*(?:(?:gem|mint|mt|pristine|graded|by|from|von|bei|black|label)\b[\s\-]*){0,3}$", re.ASCII)
LABELS = [(r["id"], re.compile(r["pattern"], re.ASCII), r.get("grader")) for r in RULES["labels"]]
NOT_GRADED, GRADED_WORDS = _words(RULES["not_graded"]), _words(RULES["graded_words"])
AUTHENTIC = re.compile(r"\b(?:authentic|auth)\b", re.ASCII)  # genuine, but without a grade
CERTIFICATE = re.compile(r"(?:\b(?:cert\w*|zertifikat\w*|nr|no)|#)[\s.:#]*[0-9]{7,10}\b", re.ASCII)


@dataclass(frozen=True)
class Grade:
    grader: str
    grade: str  # "10", "9.5" ...
    label: str = ""  # "Black Label", "Pristine", "Perfect"

    @property
    def name(self) -> str:
        return " ".join(x for x in (self.grader, self.grade.replace(".", ","), self.label) if x)


@dataclass
class Verdict:
    language: str | None = None
    issues: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    good: list[str] = field(default_factory=list)
    graded: Grade | None = None
    graded_unknown: bool = False  # graded, but by whom or how good is not clear

    @property
    def raw(self) -> bool:
        return self.graded is None and not self.graded_unknown

    @property
    def usable(self) -> bool:
        """Complete, and no other language named."""
        return not self.issues and self.language in (None, "en")

    @property
    def problems(self) -> list[str]:
        """Reasons against the offer in German."""
        out = [] if self.language in (None, "en") else [LANGUAGE_LABEL[self.language]]
        return out + [ISSUE_LABEL[i] for i in self.issues]


def fold(text: str | None) -> str:
    """Umlauts as ae/oe/ue, no accents, single spaces."""
    text = text or ""
    for old, new in UMLAUTS:
        text = text.replace(old, new)
    text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text))
    return re.sub(r"\s+", " ", text).strip()


def _hide_negated(cased: str, low: str) -> tuple[str, str]:
    """Blank out "no scratches", "nicht japanisch", "never opened" so that only real problems are left."""
    for pattern in NEGATED:
        for m in list(pattern.finditer(low)):
            blank = " " * (m.end() - m.start())
            low = low[:m.start()] + blank + low[m.end():]
            cased = cased[:m.start()] + blank + cased[m.end():]
    return cased, low


def _language(original: str, cased: str, low: str, own: str) -> str | None:
    found = [lang for flag, lang in RULES["flags"].items() if flag in original]
    if KANA.search(original):
        found.append("ja")
    elif HANGUL.search(original):
        found.append("ko")
    elif HAN.search(original):
        found.append("zh")
    for lang, _, words, case in LANGUAGES:
        if (words.search(low) or (case and case.search(cased))) and not (own and words.search(own)):
            found.append(lang)
    langs = set(found)
    if not langs or langs == {"en"}:
        return "en" if langs else None
    if "en" in langs:
        return "asia" if langs == {"en", "asia"} else "mixed"
    return next(lang for lang, *_ in LANGUAGES if lang in langs)


def _label(grader: str, grade: str, window: str) -> str:
    if grade != "10":
        return ""
    for name, pattern, only in LABELS:
        if (not only or only == grader) and pattern.search(window):
            return name
    return "Pristine" if grader == "BGS" else ""  # a BGS 10 is always "Pristine" or "Black Label"


def _grading(cased: str, low: str) -> tuple[Grade | None, bool]:
    """(grade, graded by an unknown company or with an unclear grade)"""
    found: list[Grade] = []
    named = False
    for rule in RULES["graders"]:
        hits = []
        words = "|".join(rule["words"])
        if rule.get("any_case"):
            hits += re.finditer(rf"\b(?:{words})(?![a-z])", low, re.ASCII)
        elif not (rule.get("not_if") and re.search(rule["not_if"], low, re.ASCII)):
            hits += re.finditer(rf"\b(?:{words})(?![A-Za-z])", cased, re.ASCII)
        if rule.get("named"):
            hits += re.finditer(r"\b(?:" + "|".join(rule["named"]) + r")\b", low, re.ASCII)
        for m in hits:
            named = True
            window = low[max(0, m.start() - 30):m.end() + 45]
            after, before = AFTER.match(low[m.end():]), BEFORE.search(low[:m.start()])
            grade = None
            if after:
                grade = after.group(1)
            elif before and (before.group(1) or before.group(2) in ("10", "9.5", "9,5")):
                grade = before.group(2)
            elif rule["id"] == "BGS" and re.search("black ?label", window):
                grade = "10"
            if grade:
                grade = grade.replace(",", ".")
                g = Grade(rule["id"], grade, _label(rule["id"], grade, window))
                if g not in found:
                    found.append(g)
    if not found and not named and re.search("black ?label", low):
        found = [Grade("BGS", "10", "Black Label")]
    if NOT_GRADED.search(low) and not CERTIFICATE.search(low):
        return None, False  # "PSA 10 candidate", "not graded"
    if len(found) == 1:
        return found[0], False
    return None, bool(found or GRADED_WORDS.search(low) or (named and AUTHENTIC.search(low)))


def classify(text: str | None, kind: str = "card", source: str = "cardmarket", name: str = "") -> Verdict:
    """What an offer text says. `kind`: "card" or "sealed" (display, box, collection); `source`: "cardmarket"
    (comment), "ebay" (title) or "description"; `name`: the product's own name, whose words prove nothing
    ("Chinese 3rd Anniversary Set" is an English product)."""
    original = text or ""
    cased = fold(original)
    low = cased.lower()
    if len(low) != len(cased):
        cased = low
    own = fold(name).lower()
    grade, unknown = _grading(cased, low) if kind == "card" else (None, False)
    plain = low
    cased, low = _hide_negated(cased, low)
    verdict = Verdict(language=_language(original, cased, low, own), graded=grade, graded_unknown=unknown)
    for rule, words in ISSUES:
        if rule.get("only") and rule["only"] != source:
            continue
        if not words.search(low) or (own and words.search(own)):
            continue
        if kind in rule.get("block", []):
            verdict.issues.append(rule["id"])
        elif kind in rule.get("hint", []):
            verdict.hints.append(rule["id"])
    for rule, words in GOOD:
        if words.search(plain) and not set(rule["unless"]) & set(verdict.issues + verdict.hints):
            verdict.good.append(rule["id"])
    return verdict


# Descriptions of shops continue with terms and conditions: those sentences say nothing about the item.
LEGAL = re.compile(r"widerrufsbelehrung|widerrufsrecht|widerrufsformular|impressum|allgemeine geschaeftsbedingungen|\bagb\b|"
                   r"datenschutz|privatverkauf|gewaehrleistung|garantie|return policy|shipping policy|terms and conditions|"
                   r"versandkosten|versandbedingungen|kundeninformation", re.ASCII)
CONDITIONAL = re.compile(r"\b(?:falls|wenn|sollten?|sofern|if|should|in case|im falle?|bei (?:beschaedigt|fehlend|defekt)\w*|"
                         r"reklam\w*|rueckgabe\w*|ruecksendung\w*|returns?|refunds?|erstatt\w*|umtausch\w*|schadensersatz\w*|"
                         r"haftung\w*|customs|zoll\w*|please|bitte)\b", re.ASCII)


def description_text(raw: str | None, limit: int = 1500) -> str:
    """The part of an eBay description (HTML) about the item: no tags, no terms and conditions, no "if damaged ..."."""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw or "")
    text = html.unescape(re.sub(r"(?i)<br\s*/?>|</(?:p|div|li|tr|h\d)>", "\n", text))
    text = re.sub(r"<[^>]+>", " ", text)
    out, size = [], 0
    for sentence in re.split(r"[\n!?;]+|\.(?:\s|$)", text):
        sentence = re.sub(r"\s+", " ", sentence).strip()
        low = fold(sentence).lower()
        if LEGAL.search(low):
            if size > 40:  # the item text is over
                break
            continue
        if sentence and not CONDITIONAL.search(low):
            out.append(sentence)
            size += len(sentence)
        if size >= limit:
            break
    return ". ".join(out)[:limit]


GRADER_NAMES = re.compile(r"\b(" + "|".join(r["id"] for r in RULES["graders"]) + r")\b", re.ASCII | re.IGNORECASE)
WORSE_THAN_NM = re.compile(r"\b(?:excellent|very good|poor|ausgezeichnet|sehr gut|schlecht|bespielt|lightly|moderately|heavily)\b",
                           re.ASCII)


def _descriptor_grade(item: dict, text: str) -> Grade | None:
    """Company and grade from eBay's own fields for graded cards; "Black Label" stands only in the text."""
    grader = grade = None
    for d in item.get("conditionDescriptors") or []:
        for value in d.get("values") or []:
            content = str(value.get("content") or "").strip()
            name = GRADER_NAMES.search(content)
            if name and not grader:
                grader = name.group(1).upper()
            elif not grader and "beckett" in content.lower():
                grader = "BGS"
            number = re.match(r"(10|[1-9](?:[.,]5)?)(?=\s|$)", content)
            if number and not grade:
                grade = number.group(1).replace(",", ".")
    return Grade(grader, grade, _label(grader, grade, fold(text).lower())) if grader and grade else None


def item_verdict(item: dict, kind: str = "card", name: str = "") -> Verdict:
    """Everything an eBay offer (getItem) says about itself: title, description, item specifics and grading fields.
    Another language or a missing part anywhere counts against the offer."""
    title, body = item.get("title") or "", ". ".join(x for x in (
        item.get("conditionDescription"), description_text(item.get("description") or item.get("shortDescription"))) if x)
    head, text = classify(title, kind, "ebay", name), classify(body, kind, "description", name)
    aspects = {fold(a.get("name")).lower(): str(a.get("value") or "") for a in item.get("localizedAspects") or []}
    said = aspects.get("sprache") or aspects.get("language")
    langs = {x for x in (head.language, text.language, classify(f"Sprache: {said}").language if said else None) if x}
    out = Verdict(language=(langs.pop() if len(langs) == 1 else "mixed" if langs else None),
                  issues=list(dict.fromkeys(head.issues + text.issues)), hints=list(dict.fromkeys(head.hints + text.hints)),
                  good=list(dict.fromkeys(head.good + text.good)))
    if kind != "card":
        return out
    if (item.get("lotSize") or 0) > 1 and "bundle" not in out.issues:
        out.issues.append("bundle")
    field_grade = _descriptor_grade(item, f"{title} {body}")
    if field_grade:
        same = not head.graded or (head.graded.grader, head.graded.grade) == (field_grade.grader, field_grade.grade)
        out.graded, out.graded_unknown = (field_grade, False) if same else (None, True)
        return out
    out.graded, out.graded_unknown = head.graded or text.graded, head.graded_unknown
    contents = " ".join(str(v.get("content") or "") for d in item.get("conditionDescriptors") or [] for v in d.get("values") or [])
    if out.raw and WORSE_THAN_NM.search(fold(contents).lower()):
        out.issues.append("condition")
    return out
