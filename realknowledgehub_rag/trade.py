"""Resolve trade statistics by dataset, classification, flow and denominator.

No page numbers, period defaults or values are built into the query planner.
"""

import re
from itertools import pairwise

from realsoft_pdf import normalize_for_search

from .answers import number
from .books import label_key
from .dimensions import _countries
from .language import normalize_question, spelling_key
from .labels import indicator
from .statistical import (
    Plan,
    Unresolved,
    label,
    one,
    pct,
    same_unit,
    signed,
    total,
    val,
)

INDICATORS = r"foreign trade indicators|مؤشرات التجارة الخارجية"
PAYMENTS = r"balance of payments|ميزان المدفوعات"
PARTNERS = r"major exporting countries|اهم الدول المصدرة"
REGIONS = r"imports by continents|الواردات.*المجموعات الجغرافية"
DESTINATIONS = r"re.export by region|الصادرات.*المجموعات الجغرافية"
CUSTOMS = r"customs outlets|المنافذ الجمركية"
ORIGIN = r"exports to gulf|الصادرات.*المنشا.*مجلس التعاون"
HS = r"h[. ]*s[. ]+sections|اقسام النظام المنسق"
SITC = r"\bsitc\b|التصنيف الدولي للتجارة"
IMPORT = r"\bimports?\b|واردات"
EXPORT = r"\bexports?\b|صادرات"
REEXPORT = r"re[ -]*exports?|اعادة (?:ال)?تصدير"
NONOIL = r"non[ -]*oil|غير (?:ال)?نفطي"
GULF = r"\bg\.?c\.?c\b|مجلس التعاون|الخليج"
COMMODITIES = r"\bhs\b|النظام المنسق"
SECTIONS = r"(?:sections?|قسم|مجموع[هة]|group)\s*(?:sitc\s*)?(?:رقم\s*)?(\d+)\b"
OIL = [
    ("النفط الخام", r"crude oil|النفط الخام"),
    ("النفط المصفى", r"refined oil|النفط (?:المصفى|المكرر)"),
    ("الغاز الطبيعي المسال", r"natural gas|\blng\b|الغاز الطبيعي"),
]
COMPONENTS = [*OIL, ("الصادرات غير النفطية", NONOIL), ("إعادة التصدير", REEXPORT)]
INBOUND = r"merchandise imports\b|^الواردات السلعية$"
OUTBOUND = r"merchandise exports\b|^الصادرات السلعية$"
EXCHANGE = r"trade exchange|حجم التبادل التجاري"
BALANCE = r"trade balance|الميزان التجاري"
UNREC = r"unrecorded|غير (?:ال)?مسجل"
REC = r"(?<!un)\brecorded\b|(?<!غير )مسجل"
MODES = {"بحر": r"^sea\b", "بر": r"^land\b", "جو": r"^air\b"}
ALL = r"^(?:grand )?total\b|^الجملة\b"
RANK = r"largest|highest|most|top |اكبر|اعلى|ترتيب"
SHARE = r"share|proportion|percent|حصة|حصت|حصص|نسب|%"
REGION = r"geographic|region|asia\b|europe|africa|oceania|america\b|arab countries|اسيا|اوروبا|امريكا|الدول العربية|مجموع[هة] جغراف|المناطق|المنطقة"
CHANGES = r"chang|trend|increas|decreas|تغير|صار|اتجاه|زياد|ارتفاع|انخف"
RANGE = r"\b(?:through|until|from|الى|من)\b"
UNKNOWN = r"other countries|الدول الاخرى"


def places(text):
    """Use the same country codes as direct comparisons. Prefer long territory names."""
    words = spelling_key(label_key(text)).split()
    names = _countries()
    codes = set()
    i = 0
    while i < len(words):
        for size in range(min(5, len(words) - i), 0, -1):
            phrase = " ".join(words[i : i + size])
            code = names.get(phrase) or names.get(phrase.removeprefix("و"))
            if code:
                codes.add(code)
                i += size
                break
        else:
            i += 1
    return codes


def top_count(text, default):
    words = {
        "two": 2,
        "three": 3,
        "five": 5,
        "خمس": 5,
        "ثلاث": 3,
        "مجموعتا": 2,
        "حصتين": 2,
    }
    m = re.search(r"\b(top|اعلى|اكبر|اول)\s+(\d{1,2})\b", text)
    return (
        int(m[2])
        if m
        else next((n for w, n in words.items() if w in text.split()), default)
    )


def class_code(row, system):
    if system == ORIGIN:
        codes = {
            i["value"]
            for i in row.passage.get("identifiers", [])
            if i["value"].isdigit()
        }
    elif system == HS:
        codes = {
            n
            for s in row.cells[0].get("section_labels", [])
            for n in re.findall(r"\d+", s["value"])
        }
    else:
        codes = set(re.findall(r"^\s*(\d+)\s*\.", row.cells[0].get("subject_ar", "")))
        if not codes:
            codes = set(re.findall(r"\b(\d+)\s*\.", row.cells[0].get("subject_en", "")))
    if codes:
        return int(one(codes))
    if not row.matches(ALL):
        raise Unresolved


def flow_cell(group, name, unit="currency"):
    return one(
        f for f in group.cells if f.get("unit_kind") == unit and direction(f) == name
    )


def direction(f):
    measure = normalize_for_search(f.get("measure", ""))
    if re.search(REEXPORT, measure):
        return "إعادة التصدير"
    if re.search(IMPORT, measure):
        return "الواردات"
    if re.search(NONOIL, measure):
        return "الصادرات غير النفطية"
    raise Unresolved


class Trade(Plan):
    def run(self):
        if not self.catalog.tables(INDICATORS) and not self.catalog.tables(PARTNERS):
            raise Unresolved
        if self.has(
            r"\b(?:usd|eur|dollars?|dinar|euro|average|median|sum|subtract|divide|difference between imports)\b|دولار|دينار|يورو|متوسط|اطرح|اجمع|مجموع |الفرق بين الواردات"
        ):
            raise Unresolved
        if self.has(
            r"\b(?:forecast|predict|estimate next|rainfall|population|inflation|gdp)\b|توقع|السكان|الامطار|التضخم"
        ):
            raise Unresolved
        if self.has(r"\b(?:monthly|month)\b|شهري|شهر") and not self.has(IMPORT):
            raise Unresolved
        self.countries = places(self.q) - {"OM"}
        self.gcc = self.has(GULF)
        self.section = re.search(SECTIONS, self.q)
        if (
            not self.section
            and self.has(SITC)
            and not self.has("revision|rev|تصنيف|مراجعة")
        ):
            self.section = re.search(r"sitc\s+(\d+)\b", self.q)
        ref = re.search(r"(?:table|جدول)\s*(\d+)\s*[-–.]\s*(\d+)", self.q)
        if ref:
            a, b = ref.groups()
            title_pattern = rf"^(?:{a}\s*-\s*{b}|{b}\s*-\s*{a})\b"
            if not self.catalog.tables(title_pattern):
                raise Unresolved
            self.gcc = self.gcc or bool(
                self.catalog.tables(title_pattern + r".*(?:" + ORIGIN + ")")
            )
        if self.has(r"\b(?:compare|between|قارن|بين)\b") and len(self.countries) > 1:
            raise Unresolved
        if self.methodology():
            return self.finish()
        if self.has(
            CUSTOMS
            + r"|sea\b|land outlets|air (?:outlets|channels)|airport|بحري(?:ة|ه)?\b|البحر\b|جوي|الجو\b|مطار|منافذ|منفذ"
        ):
            self.outlets()
        elif self.has(
            r"account|goods and services|net lending|الحساب|حساب السلع|الاقراض"
        ):
            self.accounts()
        elif self.has(SITC) or self.section or self.has(COMMODITIES):
            self.classified()
        elif (
            (self.gcc or self.countries)
            and not self.has(REEXPORT)
            and not self.has(IMPORT)
            and (self.gcc or self.has(r"origin|منشا"))
        ):
            self.origin(None)
        elif (
            self.has(REGION)
            and not self.has(r"destination|وجهة")
            and not self.has(REEXPORT)
        ):
            self.regions()
        elif (self.has(REEXPORT) and (self.gcc or self.countries)) or self.has(
            r"destination|importing[- ]countr|الدول المستوردة|وجهة"
        ):
            self.destinations()
        elif self.has(
            r"exporting countr|supplier|دول[ة]? (?:مصدر|مورد)|شركاء الواردات|import partner|الدول الاخرى"
        ) or (self.countries and self.has(IMPORT)):
            self.partners()
        elif self.countries:
            raise Unresolved
        else:
            self.indicators()
        return self.finish()

    def indicators(self):
        self.bind(INDICATORS)
        y = self.year
        if self.has(
            r"services|خدمات|\b(?:rice|cars|gold|fish|textiles|food|dates|copper)\b|ارز\b|سيارات|تمور|ذهب|نحاس|الكهرباء|electricity"
        ):
            raise Unresolved
        if self.has(BALANCE):
            if self.has(IMPORT + "|" + EXPORT):
                raise Unresolved
            years = (
                self.years if self.has(RANGE + "|بين|between|سنوي") else self.request
            )
            for year in years:
                self.show("الميزان التجاري", self.get(BALANCE, year))
            if min(self.request) < min(self.available):
                self.missing_period()
            return
        if self.has(UNREC + "|" + REC) and not self.has(r"headline|ابرز"):
            if len(self.request) > 1 or self.has(SHARE):
                raise Unresolved
            both = self.has(
                r"compare|قارن|تمييز|يميز|distinguish|total imports|اجمالي الواردات"
            ) or (
                self.has(UNREC) and re.search(REC, re.sub(UNREC + r"\w*", "", self.q))
            )
            if both:
                self.add("يميّز الجدول بين المسجّل وغير المسجّل وإجمالي الواردات.")
            if both or not self.has(UNREC):
                self.show("الواردات المسجلة", self.get(r"\brecorded\b"))
            if both or self.has(UNREC):
                self.show("الواردات غير المسجلة", self.get(UNREC))
            if both:
                self.show("إجمالي الواردات السلعية", self.get(INBOUND))
            return
        if self.has(r"components|مكونات|مكوناتها") and self.has(EXPORT):
            self.export_mix(COMPONENTS)
            return
        components = [pair for pair in COMPONENTS if self.has(pair[1])]
        if components and not self.has(IMPORT):
            if len(self.request) > 1:
                raise Unresolved
            if self.has(SHARE) or self.has("combined|مجمع"):
                self.export_mix(components)
            else:
                for name, key in components:
                    self.show(name, self.get(key))
            return
        metrics = [
            ("التبادل التجاري", EXCHANGE),
            ("الواردات السلعية", INBOUND),
            ("الصادرات السلعية", OUTBOUND),
        ]
        chosen = [
            k
            for k, pattern in zip(metrics, [EXCHANGE, IMPORT, EXPORT], strict=True)
            if self.has(pattern)
        ]
        if not chosen:
            raise Unresolved
        if self.has(r"headline|ابرز|oil.and.gas|النفط والغاز"):
            self.headlines(metrics)
        elif self.has(
            r"sum|difference|\bratio\b|subtract|مجموع|الفرق|اطرح|احسب|كهرباء|electricity"
        ):
            raise Unresolved
        elif self.has(r"trend|اتجاه") and len(self.years) > 2:
            self.trend(chosen)
        elif self.has(CHANGES) and len(self.request) == 2:
            for name, key in chosen:
                self.changes(name, self.get(key, self.request[0]), self.get(key, y))
        elif (
            len(chosen) == 1
            and len(self.request) == 1
            and not self.has(SHARE + "|" + CHANGES)
        ):
            name, key = chosen[0]
            if self.has(
                r"\b(oil|gas|food|cars|rice|gold|metals|machinery|services|fuel|agricultural|fish|products?|to |from )\b|النفط|الغاز|السيارات|الاسماك|الذهب|خدمات|الى |من دولة"
            ):
                raise Unresolved
            f = self.get(key)
            self.show(name, f)
            if (
                self.has(r"\bomr\b|ريال|rials?")
                and f.get("currency") == "OMR"
                and f.get("normalized_value") is not None
            ):
                self.add(f"بالريال العُماني {number(f['normalized_value'])} ريال.")
        else:
            raise Unresolved

    def show(self, name, f):
        self.add(f"{name} عام {f['year']} · {f['value']} {f['unit']}", f)

    def export_mix(self, components):
        base = self.get(OUTBOUND)
        self.show("إجمالي الصادرات السلعية", base)
        items = [self.get(key) for _, key in components]
        same_unit([base, *items])
        for (name, _), f in zip(components, items, strict=True):
            self.add(
                f"{name} {f['value']} {f['unit']}، حصته المحسوبة {pct(val(f), val(base))}.",
                f,
            )
        if 1 < len(items) < len(COMPONENTS):
            self.add(
                f"المجموع {number(total(items))} {base['unit']}، أي {pct(total(items), val(base))} من الإجمالي."
            )
        for chart in self.chart("structure of merchandise exports|هيكل الصادرات"):
            if len(chart["years"]) == 1 and self.year not in chart["years"]:
                self.cite(chart)
                self.add(
                    f"حُسبت الحصص من جدول {self.year}. رسم هيكل الصادرات يخص {chart['years'][0]}."
                )

    def headlines(self, metrics):
        for p in self.book.prose:
            if "التبادل التجاري" in p["text"] and (
                m := re.search(
                    r"(?<!\d)(?:19|20)\d{2}(?!\d)", p["text"].split("\n[PDF ")[0]
                )
            ):
                self.cite({"id": p["metadata"]["source_id"], **p["metadata"]})
                self.add(
                    f"أبرز النتائج في المقدمة تخص {m[0]}. الأرقام التالية محسوبة من الجداول."
                )
                break
        for name, key in metrics:
            self.changes(name, self.get(key, self.year - 1), self.get(key))
        for year in [self.year - 1, self.year]:
            fuels = [self.get(k, year) for _, k in OIL]
            base = self.get(OUTBOUND, year)
            same_unit([base, *fuels])
            self.add(
                f"حصة النفط والغاز المحسوبة في {year} بلغت {pct(total(fuels), val(base))}.",
                *fuels,
                base,
            )

    def missing_period(self):
        self.limitation(
            f"لا يغطي الجدول كامل المدة المطلوبة من {self.request[0]} إلى {self.request[-1]}. السنوات المتاحة {min(self.available)}–{max(self.available)}."
        )

    def trend(self, metrics):
        if self.request[0] < min(self.available):
            self.missing_period()
        for c in self.chart("merchandise exports & imports|الصادرات والواردات السلعية"):
            self.cite(c)
            self.add(
                f"يمتد محور الرسم من {min(c['years'])} إلى {max(c['years'])}، وقراءاته تقديرية. التحليل التالي للسنوات الموثقة في الجدول."
            )
        series = []
        for name, key in metrics:
            cells = [self.get(key, y) for y in self.years]
            series.append(cells)
            same_unit(cells)
            peak = max(cells, key=val)
            self.changes(name, cells[0], cells[-1])
            self.add(f"ذروة {name} عام {peak['year']}.", *cells)
            turns = [
                (
                    "ارتفاع"
                    if val(b) > val(a)
                    else "انخفاض"
                    if val(b) < val(a)
                    else "استقرار"
                )
                + f" في {b['year']}"
                for a, b in pairwise(cells)
            ]
            self.add("، ".join(turns) + ".")
        if len(series) == 2 and all(
            val(b) > val(a) for a, b in zip(*series, strict=True)
        ):
            self.add(
                f"تجاوزت {metrics[1][0]} {metrics[0][0]} في كل سنوات الجدول المعروضة."
            )

    def accounts(self):
        self.bind(PAYMENTS)
        current = r"^a[. ]+current account|^current account\b"
        goods = r"^\d+\s*-\s*goods and services"
        if len(self.request) > 1 and not self.has(r"goods and services|السلع والخدمات"):
            raise Unresolved
        if self.has(r"financial|المالي"):
            self.show(
                "رصيد الحساب المالي", self.get(r"^(?:c[. ]+)?financial account\b")
            )
        elif self.has(r"capital|راسمال|اقراض"):
            if self.has(r"current|الجاري|net lending|اقراض"):
                self.show(
                    "صافي الإقراض للحسابين الجاري والرأسمالي معًا",
                    self.get(r"^net lending.*(?:capital|a\s*\+\s*b)"),
                )
            else:
                self.show("الحساب الرأسمالي", self.get(r"^b[. ]+capital account"))
        elif self.has(r"goods and services|السلع والخدمات"):
            if self.request[0] < min(self.available):
                self.missing_period()
            for year in self.years:
                self.show("رصيد السلع والخدمات", self.get(goods, year))
        elif self.has(r"current|الجاري"):
            f = self.get(current)
            self.show("رصيد الحساب الجاري", f)
            if self.has(r"break down|component|بنود|مكون|فصل"):
                parts = [
                    self.get(k)
                    for k in [
                        goods,
                        r"^\d+\s*-\s*primary income",
                        r"^\d+\s*-\s*secondary income",
                    ]
                ]
                for name, part in zip(
                    ["السلع والخدمات", "الدخل الأولي", "الدخل الثانوي"],
                    parts,
                    strict=True,
                ):
                    self.show(name, part)
                self.reconcile(parts, f)
        else:
            raise Unresolved

    def classified(self):
        code = int(self.section[1]) if self.section else None
        if self.has("weight|وزن|tonne") and (self.gcc or self.countries):
            raise Unresolved
        if not self.has(SITC) and (self.gcc or self.countries):
            self.origin(code)
            return
        system = SITC if self.has(SITC) else HS
        self.bind(system)

        def index(year):
            groups = {}
            for row in self.rows:
                if not any(f["year"] == year for f in row.cells):
                    continue
                key = class_code(row, system)
                if key in groups:
                    raise Unresolved
                groups[key] = row
            return groups

        groups = index(self.year)
        keys = sorted(k for k in groups if k is not None)
        prefix = "مجموعة SITC" if system == SITC else "قسم HS"
        if not keys:
            raise Unresolved
        if code is not None and code not in keys:
            self.cite(groups[keys[0]].passage)
            self.cite(groups[keys[-1]].passage)
            self.status = "clarification"
            self.add(
                f"لا يتوفر {prefix} رقم {code}. نطاق التصنيف المعروض {keys[0]}–{keys[-1]}. هل تقصد الفصل {code} أو تصنيفًا آخر؟"
            )
            return
        if code is None and self.has(RANK):
            self.rank_classes(groups, index, keys, prefix)
            return
        if code not in groups:
            raise Unresolved
        heading = f"{prefix} {code}" if code is not None else "إجمالي الأقسام"
        self.add(heading)
        need_weight = self.has(r"weight|وزن|tonne")
        flows = []
        if self.has(IMPORT):
            flows.append("الواردات")
        if self.has(REEXPORT):
            flows.append("إعادة التصدير")
        if self.has(NONOIL) or self.has(EXPORT) and not self.has(REEXPORT):
            flows.append("الصادرات غير النفطية")
        if not flows:
            raise Unresolved
        for name in flows:
            for unit in ["currency", "ton"] if need_weight else ["currency"]:
                f = flow_cell(groups[code], name, unit)
                if len(self.request) == 2:
                    prior = index(self.request[0])
                    if code not in prior:
                        raise Unresolved
                    self.changes(name, flow_cell(prior[code], name, unit), f)
                else:
                    self.show(name, f)

    def rank_classes(self, groups, index, keys, prefix):
        def imports(group):
            return flow_cell(group, "الواردات")

        if not self.has(IMPORT):
            raise Unresolved
        count = top_count(self.q, 3)
        if len(self.request) == 2 and self.has(CHANGES):
            prior = index(self.request[0])
            if not all(k in prior for k in keys):
                raise Unresolved
            pairs = {k: (imports(prior[k]), imports(groups[k])) for k in keys}
            for k in sorted(
                keys, key=lambda k: val(pairs[k][1]) - val(pairs[k][0]), reverse=True
            )[:count]:
                self.changes(f"{prefix} {k}، {groups[k].name}", *pairs[k])
        elif self.has(SHARE) and None in groups:
            base = imports(groups[None])
            self.show("إجمالي الواردات المسجلة", base)
            for k in sorted(keys, key=lambda k: val(imports(groups[k])), reverse=True)[
                :count
            ]:
                f = imports(groups[k])
                same_unit([f, base])
                self.add(
                    f"{prefix} {k}، {groups[k].name}، {f['value']} {f['unit']} وحصتها المحسوبة من الإجمالي {pct(val(f), val(base))}.",
                    f,
                )
        else:
            raise Unresolved

    def origin(self, code):
        if len(self.request) > 1 or self.has(SHARE):
            raise Unresolved
        self.bind(ORIGIN)
        row = one(
            r
            for r in self.rows
            if any(f["year"] == self.year for f in r.cells)
            and class_code(r, ORIGIN) == code
        )
        base = row.cell(self.year, measure=r"total|جملة")
        parts = [
            f
            for f in row.cells
            if f["year"] == self.year and f != base and f.get("unit_kind") == "currency"
        ]
        same_unit([base, *parts])
        title = self.catalog.titles[base["table_id"]]
        origin = "العُماني" if re.search(r"omani|العماني", title) else "المحلي"
        self.add(
            f"الصادرات غير النفطية ذات المنشأ {origin} إلى دول مجلس التعاون"
            + (f" ضمن القسم {code} من النظام المنسق" if code is not None else "")
            + f" في {self.year}، بوحدة {base['unit']}."
        )
        if self.countries:
            parts = [
                one(f for f in parts if c in places(f["measure"]))
                for c in sorted(self.countries)
            ]
        if not parts:
            raise Unresolved
        if self.has(RANK):
            parts.sort(key=val, reverse=True)
            self.add(
                f"أعلى قيمة كانت من نصيب {parts[0]['measure'].splitlines()[0]}. الترتيب من الأعلى إلى الأدنى"
            )
        for f in parts:
            self.add(f"{' '.join(f['measure'].split())} {f['value']}", f)
        if not self.countries:
            self.reconcile(parts, base)

    def outlets(self):
        if self.has(r"\b(?:weight|tonnes?|tons?|quantity)\b|وزن|بالطن|كمية"):
            raise Unresolved
        self.bind(CUSTOMS, unit_kind="currency")
        if self.request[0] < min(self.available):
            self.missing_period()
            for c in self.chart(CUSTOMS):
                if c["kind"] == "bar":
                    self.cite(c)
                    self.add(
                        "قراءات الرسم تقديرية وتحتاج مراجعة الأصل قبل اعتبارها أرقامًا دقيقة."
                    )
        if self.has(r"muscat|مسقط"):
            for r in self.rows:
                if not r.matches(r"muscat|musact|مسقط"):
                    continue
                cargo = self.has("cargo|شحن")
                passenger = self.has("passenger|ركاب")
                if cargo != passenger and not r.matches(
                    "شحن|cargo" if cargo else "ركاب|passenger"
                ):
                    continue
                self.show(r.name, r.cell(self.year))
            return
        chosen = [
            k
            for k, pattern in zip(
                MODES, [r"\bsea\b|بحر", r"\bland\b|البر", r"\bair\b|جو"], strict=True
            )
            if self.has(pattern)
        ]
        if not chosen:
            raise Unresolved
        if self.has(RANK):
            mode = one(chosen)
            active = False
            candidates = []
            for row in self.rows:
                if row.matches(ALL):
                    active = False
                elif any(row.matches(x) for x in MODES.values()):
                    active = row.matches(MODES[mode])
                elif active:
                    candidates.append(row)
            if not candidates:
                raise Unresolved
            same_unit([r.cell(self.year) for r in candidates])
            winner = max(candidates, key=lambda r: val(r.cell(self.year)))
            self.show("أعلى منفذ " + winner.name, winner.cell(self.year))
            return
        for year in self.years:
            base = self.get(ALL, year)
            self.add(
                f"الواردات المسجلة في {year}، بوحدة {base['unit']}. الحصص محسوبة من الإجمالي {base['value']}.",
                base,
            )
            for mode in chosen:
                f = self.get(MODES[mode], year)
                same_unit([f, base])
                self.add(f"عبر ال{mode} {f['value']} ({pct(val(f), val(base))})", f)

    def partners(self):
        self.bind(PARTNERS)
        if self.request[0] < min(self.available):
            self.missing_period()
        for year in self.years:
            rows = [r for r in self.rows if not r.matches(ALL + "|" + UNKNOWN)]
            same_unit([r.cell(year) for r in rows])
            ranked = sorted(rows, key=lambda r: val(r.cell(year)), reverse=True)
            if self.has(UNKNOWN):
                matches = [self.find(UNKNOWN, year)]
            elif self.has(RANK):
                matches = ranked[: top_count(self.q, 1)]
            elif self.countries:
                matches = [
                    one(r for r in ranked if c in places(r.key))
                    for c in sorted(self.countries)
                ]
            else:
                raise Unresolved
            self.add(f"الواردات المسجلة في {year} وحصة كل مورّد من الإجمالي")
            for row in matches:
                f = row.cell(year)
                share = row.cell(year, "percent")
                rank = f"المرتبة {ranked.index(row) + 1}، " if row in ranked else ""
                name = "الدول الأخرى" if row.matches(UNKNOWN) else row.name
                self.add(
                    f"{rank}{name} {f['value']} {f['unit']} ({share['value']}%).",
                    f,
                    share,
                )

    def destinations(self):
        self.bind(DESTINATIONS)
        y = self.year
        self.add(f"الصادرات غير النفطية وإعادة التصدير معًا في {y}")
        if self.gcc:
            parent = self.find(GULF)
            base = parent.cell(y)
            self.show("إجمالي مجلس التعاون", base)
            if self.has("by |each|حسب|وجهة|كل دول"):
                parts = []
                for row in self.rows:
                    if (
                        parent.passage["row"] in row.cells[0].get("ancestor_rows", [])
                        and row.passage["table_id"] == parent.passage["table_id"]
                    ):
                        parts.append(row.cell(y))
                        self.show(row.name, parts[-1])
                self.reconcile(parts, base)
            return
        rows = [
            r
            for r in self.rows
            if r.cells[0].get("ancestor_rows")
            and not r.matches(r"\bother\b|free zones|g\.c\.c")
        ]
        if self.request[0] < min(self.available):
            self.missing_period()
            self.add(
                "لا يمكن تحديد الوجهة الأكثر تغيرًا دون سنة الأساس. أكبر الوجهات المسماة في سنة النهاية فقط"
            )
            ranked = sorted(rows, key=lambda r: val(r.cell(y)), reverse=True)
            selected = ranked[:5]
        elif self.countries and len(self.request) == 1:
            selected = []
        else:
            raise Unresolved
        for c in sorted(self.countries):
            match = one(r for r in rows if c in places(r.key))
            if match not in selected:
                selected.append(match)
        for row in selected:
            self.show(row.name, row.cell(y))

    def regions(self):
        self.bind(REGIONS)
        year = self.year
        roots = [
            r
            for r in self.rows
            if not r.cells[0].get("ancestor_rows") and not r.matches(ALL)
        ]
        if not roots:
            raise Unresolved
        roots.sort(key=lambda r: val(r.cell(year)), reverse=True)

        def mentioned(row):
            for s in [row.cells[0].get("subject_en", ""), row.name]:
                token = spelling_key(label_key(re.sub(r"\([^)]*\)", "", label(s))))
                if token and token in spelling_key(label_key(self.q)):
                    return True
            return False

        selected = [r for r in roots if mentioned(r)]
        aggregate = self.has(r"other regions|المناطق الاخرى|باقي المناطق")
        if not selected and self.countries:
            raise Unresolved
        if not selected or self.has("each |كل |تركيب"):
            selected = roots
        self.add(f"الواردات المسجلة حسب المنطقة في {year}")
        for r in selected:
            share = r.cell(year, "percent")
            amount = r.cell(year)
            if len(self.request) == 2:
                old = r.cell(self.request[0], "percent")
                self.add(
                    f"{r.name} من {old['value']}% عام {old['year']} إلى {share['value']}% عام {year} ({signed(val(share) - val(old))} نقطة مئوية).",
                    old,
                    share,
                )
            else:
                self.add(
                    f"{r.name} {amount['value']} {amount['unit']} ({share['value']}% من الإجمالي).",
                    amount,
                    share,
                )
            if self.countries or self.has(RANK):
                children = [
                    child
                    for child in self.rows
                    if child.passage["table_id"] == r.passage["table_id"]
                    and r.passage["row"] in child.cells[0].get("ancestor_rows", [])
                    and not child.matches(r"\bother\b")
                ]
                if not children:
                    raise Unresolved
                winner = (
                    one(x for x in children if places(x.key) & self.countries)
                    if self.countries
                    else max(children, key=lambda x: val(x.cell(year)))
                )
                f = winner.cell(year)
                within = winner.cell(year, "percent")
                qualifier = "أكبر مورّد " if self.has(RANK) else ""
                self.add(
                    f"{qualifier}{winner.name} {f['value']} {f['unit']}، أي {within['value']}% من واردات {r.name}.",
                    f,
                    within,
                )
                if self.countries:
                    self.partners()
                    return
        if aggregate:
            others = [row.cell(year) for row in roots if row not in selected]
            base = self.get(ALL)
            same_unit([base, *others])
            self.add(
                f"المناطق الأخرى مجتمعة {pct(total(others), val(base))} محسوبة من إجمالي الواردات.",
                base,
                *others,
            )

    def methodology(self):
        """Ground definitions in the introduction and scope limits in the actual series."""
        prose = [p for p in self.book._index.passages if "table_id" not in p]

        def note(pattern, arabic=True):
            return next(
                (
                    p
                    for p in prose
                    if re.search(pattern, normalize_for_search(p["text"]))
                    and (not arabic or re.search("[ء-ي]", p["text"]))
                ),
                None,
            )

        if self.has(r"data sources|sources of data|مصادر بيانات|كمصادر|مصادر البيانات"):
            sources = []
            in_sources = False
            for p in prose:
                raw = p["text"].strip()
                if raw.startswith("مصادر البيانات"):
                    in_sources = True
                elif not raw.startswith("-"):
                    in_sources = False
                if in_sources or "sources of data" in normalize_for_search(
                    " ".join(p["section_path"])
                ):
                    sources.append(p)
            if not sources:
                raise Unresolved
            self.add("مصادر البيانات المذكورة في الكتاب")
            for p in sources:
                self.cite(p)
                self.add(" ".join(p["text"].split()))
        elif self.has(
            r"\bc\.?i\.?f\b|\bf\.?o\.?b\b|valu(?:e|ed) imports and exports|يقيم.*الواردات|اساس تقييم"
        ):
            p = note(r"c\.?i\.?f")
            if not p or not re.search(r"f\.?o\.?b", p["text"], re.I):
                raise Unresolved
            if not all(
                w in p["text"] for w in ("للواردات", "للصادرات", "إعادة التصدير")
            ):
                raise Unresolved
            self.cite(p)
            text = " ".join(p["text"].split())
            self.add(
                "CIF (Cost, Insurance and Freight) للواردات وFOB (Free on Board) للصادرات وإعادة التصدير."
            )
            self.add(
                next(
                    (s for s in re.split(r"(?<=\.)\s+(?=[ء-ي])", text) if "سيف" in s),
                    text,
                )
            )
        elif self.has(COMMODITIES + "|" + SITC) and self.has(
            r"mean\b|refer|difference|مقصود|معني|يعني|تشير|الفرق|هل هو"
        ):
            p = note(r"النظام المنسق")
            if not p:
                raise Unresolved
            self.cite(p)
            text = " ".join(p["text"].split())
            self.add(
                "HS هو النظام المنسق. "
                + " ".join(
                    x
                    for x in re.split(r"(?<=\.)\s+(?=[ء-ي])", text)
                    if "النظام المنسق" in x or "التصنيف الدولي" in x
                )
            )
            english = note(r"sitc revision", False)
            if english:
                self.cite(english)
                self.add(" ".join(english["text"].split()).split(". ")[0] + ".")
        elif self.has(
            r"provisional|final\b|revis(?:ed|ion)|updated|تحديث|عدلت|نهائي|حدثت"
        ) and not self.has(SITC):
            self.bind(INDICATORS)
            if note(r"revised|updated|مراجعة البيانات|تحديث البيانات", False):
                raise Unresolved
            if not self.provisional:
                raise Unresolved
            for y in sorted(self.provisional):
                f = self.get(INBOUND, y)
                if f.get("data_status") != "provisional":
                    raise Unresolved
                self.add(
                    f"البيانات الموسومة بأنها مبدئية تخص {y}. غياب العلامة عن سنة أخرى لا يثبت أنها نهائية.",
                    f,
                )
                prior = sorted(yr for yr in self.available if yr < y)
                if prior:
                    latest = self.get(INBOUND, prior[-1])
                    if not latest.get("data_status"):
                        self.add(
                            f"سنة {prior[-1]} غير موسومة بأنها مبدئية في الجدول.",
                            latest,
                        )
                if self.has("revis|updated|عدلت|تحديث|حدثت"):
                    covered = [self.get(INBOUND, yr) for yr in prior if yr <= self.year]
                    if covered:
                        self.add(
                            "تشمل السنوات السابقة المعروضة في الجدول "
                            + "، ".join(str(v["year"]) for v in covered)
                            + ".",
                            *covered,
                        )
            self.limitation(
                "لم أجد في ملاحظات هذا الفصل تفسيرًا صريحًا لمراجعة أرقام السنوات السابقة."
            )
        elif self.has(r"minus sign|علامة السالب|اشارة السالب"):
            p = note("دائن")
            if not p or note("minus sign|علامة السالب|اشارة السالب", False):
                raise Unresolved
            self.cite(p)
            self.limitation(
                "لم أجد تعريفًا صريحًا لإشارة السالب في الملاحظة. تُحفظ القيم بإشاراتها كما نُشرت."
            )
            self.add(" ".join(p["text"].split()))
        elif self.has(r"formula|معادلة|صيغة") and self.has(BALANCE + "|" + EXCHANGE):
            if note(r"formula|معادلة", False):
                raise Unresolved
            self.bind(INDICATORS)
            for pattern in (BALANCE, EXCHANGE):
                self.cite(self.find(pattern).passage)
            self.limitation(
                "ينشر الجدول قيم التبادل التجاري والميزان التجاري. لم أجد في الفصل صيغة حساب صريحة لهما، فلا أنسب معادلة مستنتجة للكتاب."
            )
        elif self.has(r"monthly|month\b|شهر") and self.has(IMPORT):
            self.bind(INDICATORS)
            if any(
                re.search("month|شهري|شهر", t) for t in self.catalog.titles.values()
            ):
                raise Unresolved
            self.cite(self.find(INBOUND).passage)
            self.limitation(
                f"يعرض الجدول بيانات سنوية. لا تتوفر فيه واردات مفصلة لكل شهر من {self.year}."
            )
        elif (
            self.countries
            and self.has(r"\btrade\b|تجارة")
            and not self.has(IMPORT + "|" + EXPORT + "|" + REEXPORT)
        ):
            names = []
            for pattern in (REGIONS, DESTINATIONS):
                self.bind(pattern)
                self.cite(self.rows[0].passage)
                for row in self.rows:
                    if places(row.key) & self.countries:
                        self.cite(row.passage)
                        names.append(row.name)
            if not names:
                raise Unresolved
            self.status = "clarification"
            self.add(
                f"هل تقصد الواردات من {names[-1]}، أم الصادرات غير النفطية إليها، أم إعادة التصدير؟ يفصل الكتاب اتجاه الواردات عن جدول الصادرات غير النفطية وإعادة التصدير المجمّعة."
            )
        else:
            return False
        return True


# Topic routing is independent of page numbers and publication-specific table IDs.
_TRADE_TOPICS = re.compile(
    "|".join(
        (
            IMPORT,
            EXPORT,
            REEXPORT,
            NONOIL,
            SITC,
            COMMODITIES,
            GULF,
            PAYMENTS,
            r"\b(?:trade|customs|cif|fob|account balance|net lending|goods and services)\b",
            r"(?:current|financial|capital)[- ]account|trade balance|importing[- ]countr",
            r"تجار[ةه]\b|(?:ميزان|تبادل|فائض|عجز) (?:ال)?تجاري\b|الجمركي|الحساب (?:الجاري|المالي)|الاقراض|حساب السلع والخدمات",
            r"sea (?:customs )?outlet|منفذ بحري|منافذ|وجهة|destination|دول موردة|exporting countries",
            r"\blng\b|الغاز الطبيعي المسال",
        )
    )
)


def question_scope(book, question, anchors=()):
    """Resolve explicit chapter names, then document references and domain vocabulary."""
    chapters = book.chapters
    if not chapters.sections:
        return None
    if anchors:
        owners = {
            chapters.containing(book.by_id[uid]["metadata"]["source_page"])
            for uid in anchors
            if uid in book.by_id
        }
        if len(owners) == 1:
            return next(iter(owners))
    query = normalize_question(question)
    named = [c for c in chapters.sections if c.matches(query)]
    # A price basket can have the same name as a chapter (transport, health...).
    # Keep explicit chapter/table references, otherwise let the index label
    # select the chapter instead of the commodity alone.
    if indicator(query)[0] == "index_points" and not re.search(r"\b(?:chapter|section|(?:ال)?(?:باب|فصل|قسم))\b", query):
        named = [c for c in named if indicator(c.title)[0] == "index_points"]
    if named:
        return named[0] if len(named) == 1 else None
    ref = re.search(r"(?:table|جدول)\s*(\d+)\s*[-–.]\s*(\d+)", query)
    if ref:
        first, last = ref.groups()
        for left, right in ((last, first), (first, last)):
            section = chapters.anchored(rf"^{left}\s*-\s*{right}\b")
            if section:
                return section
    if _TRADE_TOPICS.search(query):
        return chapters.anchored(INDICATORS + "|" + PARTNERS)
    return None


def trade_answer(book, question):
    try:
        if book.chapter is None and book.chapters.sections:
            chapter = question_scope(book, question)
            if chapter is None:
                return None
            book = book.chapters.view(chapter)
        return Trade(book.statistical_tables, question).run()
    except Unresolved:
        return None
