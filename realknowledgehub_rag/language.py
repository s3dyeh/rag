"""Query-only Arabic and Gulf phrasing. Stored records and identifiers never change."""

import re

from realsoft_pdf import normalize_for_search
from realsoft_pdf.currencies import MENTION, currency_code
from realsoft_pdf.resources import YEAR_PATTERN

# Match complete phrases, longest forms first. Preserve qualifiers, negation,
# place names, currencies, numerical signs and the original question.
_LEAD = re.compile(r"^(?:طيب|انزين|زين|تمام|اوكي)\b[\s,،]*")
_AND = re.compile(r"^و(?=ال|كم\b|شكثر\b|بكم\b|وش\b|في\b|عام\b|سنة\b|سنه\b|\s|\d)")
_REQUEST = re.compile(
    r"^(?:(?:السلام عليكم|لو سمحت|من فضلك|ممكن|تكفى|الله يعافيك|يا ليت|ياليت|"
    r"ابي|ابغي|ابغى|ابغا|بغيت|ودي|اريد|احتاج|نبي|نبغى|نبا|ابا|"
    r"اني اعرف|اعرف|اشوف|اعطيني|اعطني|عطني|عطنا|ورني|وريني|"
    r"خبرني|قول لي|قولي|طلع لي|طلعلي|احسب لي|احسبلي|ياليتك)\b[\s,،]*)+"
)
_WHAT = r"(?:وش|وشو|ويش|ايش|شو|شنو|شنهو|شنهي|وشهو|وشهي)"
_RULES = (
    (rf"(?:{_WHAT}\s+كثر|شكثر|شكثره|شقد|اشكثر|اشقد|بكم|بجم|كم)", "كم"),
    (_WHAT, "ما"),
    (r"قارن(?:هم|هما)", "قارن"),
    (r"و?(اجمع|اطرح|اقسم)(?:هم|هما)", r"\1"),
    (r"و(اجمع|اطرح|اقسم|نسبة|نسبه|هبطت|زادت|انخفضت|ارتفعت)", r"\1"),
    (
        r"^(?:ماذا عن|ما عن|نفس المؤشر|what about)(?=\s+(?:(?:في|عام|سنة|سنه|in)\s+)*"
        + YEAR_PATTERN
        + r"\b)",
        "",
    ),
    (r"(?:السنه|سنه|السنة)", "سنة"),
    (r"كم (?:كانت |كان )?(?:وصلت?|بلغت?|صارت?|يطلع|تطلع)", "كم"),
    (r"كم (?:كانت|كان|هي|هو|حق)", "كم"),
    (r"(?:لين|لغاية|لحد)(?=\s+(?:(?:عام|سنة)\s+)?" + YEAR_PATTERN + r"\b)", "الى"),
    (r"(?:السنين|سنين|الاعوام)", "السنوات"),
    (r"كم (?:طلع|طلعت) (?=(?:مجموع|متوسط|الفرق|فرق|المجموع|المتوسط)\b)", "كم "),
    (r"(?:باي|اي) سنة", "سنة"),
    (r"سنة (?:اللي|التي)", "سنة"),
    (r"(اعلى|اقل|اكثر|اكبر|ادنى) (?:شي|شيء)", r"\1"),
    (r"و?(مجموع|متوسط)(?:هم|هما|ها)", r"\1"),
    (r"و(متوسط|مجموع|الفرق|اعلى|اقل|نمو)", r"و \1"),
    (r"كم (?:طلع|طلعت)(?!.*\b(?:من|بين)\b)", "كم"),
    (r"(?:عام|سنة) (?:كان|كانت)", "سنة"),
    (r"كم (?:قيمة|قيمه)", "كم"),
    (r"(?:بالميه|بالمية|بالمائه|بالمئه)", "بالمئة"),
)
_PHRASES = [
    (re.compile(rf"\b(?:{pattern})\b"), replacement) for pattern, replacement in _RULES
]


def _opening(original: str) -> str:
    return _LEAD.sub("", " ".join(normalize_for_search(original).split()))


def starts_with_and(original: str) -> bool:
    return bool(_AND.match(_opening(original)))


def normalize_question(original: str) -> str:
    """Normalize conversational phrasing without rewriting source evidence."""
    # Only split a leading conjunction before a known word or a year.
    text = _AND.sub("", _opening(original)).strip()
    text = _REQUEST.sub("", text)
    # Keep negative numbers, ranges and slashes in units intact.
    text = re.sub(r"(?<=\w)\s*\+\s*(?=\w)", " زائد ", text)
    text = re.sub(r"(?<=[ء-ي])\s*-\s*(?=[ء-ي])|(?<=\d)\s+-\s+(?=[ء-ي])", " ناقص ", text)
    text = re.sub(r"(?<=\w)\s*÷\s*(?=\w)|(?<=\w)\s+/\s+(?=\w)", " تقسيم ", text)
    # جم can also mean grams after an amount, so only treat it as a leading question.
    text = re.sub(r"^جم\b", "كم", text)
    for pattern, replacement in _PHRASES:
        text = pattern.sub(replacement, text)
    # The preposition ل contracts with the article in للصادرات and similar labels.
    text = re.sub(r"\bلل(?=[ء-ي]{3})", "ال", text)

    # Only remove both articles when the complete name is a known currency.
    def currency(m):
        name = f"{m[1]} {m[2]}"
        return currency_code(name) or m[0]

    text = re.sub(r"\bبال([ء-ي]+)\s+ال([ء-ي]+)\b", currency, text)
    return " ".join(text.split())


def spelling_key(label: str) -> str:
    """Use spelling variants only for complete, uniquely named Arabic subjects."""
    words = re.sub(r"\bال(?=[ء-ي]{3})", "", label)
    return re.sub(r"ة\b", "ه", words)


def requested_units(query: str) -> set[str]:
    """Constrain numeric hits when the user specifies a currency or percentage."""
    # Keep the PDF dictionary's case-sensitive ISO codes and dotted symbols.
    # Only legacy short query codes are case-insensitive ("try" is also a verb).
    # Strip both articles in phrases like "بالدينار الكويتي" before CLDR lookup.
    text = re.sub(r"\bب?ال(?=[ء-ي]{3})", "", query)
    units = {code for m in MENTION.finditer(text) if (code := currency_code(m[0]))}
    key = normalize_for_search(query)
    units.update(m.upper() for m in re.findall(r"\b(?:usd|omr|jod|aed|sar)\b", key))
    if not units and re.search(r"\b(?:dollars?|(?:بال)?دولار)\b", key):
        units.add("USD")
    if "%" in key or re.search(
        r"\b(?:percent(?:age)?|بالمئة|بالمائة|بالمية|بالميه|نسبة مئوية)\b", key
    ):
        units.add("percent")
    return units


STOP = set(
    "the a an of is was were in for how much what and did from to by which its s "
    "في من الى حسب ما كم بلغ بلغت لعام عام سنة كانت كان هو هي".split()
)


def search_terms(text: str) -> set[str]:
    words = re.findall(
        r"[+-]?\d+(?:,\d{3})*(?:\.\d+)?|[^\W\d_]+", normalize_for_search(text)
    )
    return {
        re.sub(r"^(?:وال|ال)(?=[ء-ي]{3})", "", word.replace(",", ""))
        for word in words
        if word not in STOP
    }
