"""What must not reach the AI: secrets, and values which look personal.

A secret or a personal-looking text inside what is sent becomes a short name,
and the name in a reply becomes the text again, on this computer.
"""

import re

from . import privacy

SHAPES = [
    # The user and password, and a secret value, inside an address.
    r"(?<=://)[^\s/?#'\"@]+(?=@)",
    r"(?i)(?<=[?&])[\w.%-]*(?:token|secret|password|passwd|pwd|key|sig|credential|auth)"
    r"[\w.%-]*=\K[^&\s'\"<>|#]+",
    # Keys of well-known services, and long mixed tokens.
    r"\b(?:sk|pk|rk|ghp|gho|ghs|xoxa|xoxb|xoxp|AKIA|ASIA|AIza)[-_A-Za-z0-9]{12,}",
    r"(?<![A-Za-z0-9+/])(?=[A-Za-z0-9+/]*[a-z])(?=[A-Za-z0-9+/]*[A-Z])"
    r"(?=[A-Za-z0-9+/]*[0-9])[A-Za-z0-9+/]{28,}={0,2}",
    # E-mail addresses, resident numbers, card numbers and telephone numbers.
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
    r"(?<!\d)\d{6}-[1-4]\d{6}(?!\d)",
    # The same without the dash, where the first part is a day.
    r"(?<!\d)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]) ?[1-4]\d{6}(?!\d)",
    r"(?<![\d.])(?:\d{4}[ -]){3}\d{1,4}(?![\d.])|(?<![\d.])\d{15,19}(?![\d.])",
    r"(?<![\w.])(?:\+82[- ]?|0)\d{1,2}[- .]\d{3,4}[- .]\d{4}(?![\w.])",
    r"(?<![\w.])\(0\d{1,2}\) ?\d{3,4}[- .]\d{4}(?![\w.])",
    r"(?<![\w.])\+\d{1,3}[- .]?\(?\d{1,4}\)?(?:[- .]\d{2,4}){2,3}(?![\w.])",
    r"(?<!\d)01[016789]\d{7,8}(?!\d)",
]


# A secret which a person typed after its name. Only what a person typed is read
# like this: in a job, "token: COUNT(*)" is a column.
TYPED = re.compile(
    r"""(?ix)
    (?: (?<![A-Za-z]) (?:password|passwd|pwd|secret|token|api[ _-]?key)
      | 비밀 ?번호 | 암호 | 토큰 ) (?:은|는)?
    ["']? \s* (?:==?|[:：]) \s*
    (?: "(?P<a>[^"\n]+)" | '(?P<b>[^'\n]+)' | (?P<c>[^\s,;&'"]+) )
    """
)
# A name given to what was taken out. One which stays in a draft stands for
# nothing: what it was is not kept.
PLACEHOLDER = re.compile(r"HIDDEN_\d+")


def _shape(pattern):
    # "\K" of the second shape: Python has none, so a group says what is hidden.
    if r"\K" in pattern:
        before, after = pattern.replace("(?i)", "").split(r"\K")
        return re.compile(f"(?P<keep>{before})(?P<hide>{after})", re.I)
    return re.compile(f"(?P<hide>{pattern})")


COMPILED = [_shape(p) for p in SHAPES]


def looks_secret(text):
    return any(p.search(text) for p in COMPILED)


SHORT = 6  # A known secret below this is hidden where it stands as a word.


def occurs(secret, text):
    if len(secret) < SHORT:
        return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(secret)}(?![A-Za-z0-9])", text))
    return secret in text


def strings(value):
    """Every text of a value of a job, keys as well."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from strings(v)


class Hidden:
    """The names given to what was taken out, for one request."""

    def __init__(self, places=()):
        self.names = {}  # What was taken out -> its name.
        self.places = places  # Folders and paths which say where things lie.
        self.taken = set()  # Names which a text had already.

    def name(self, text):
        if text not in self.names:
            used = self.taken | set(self.names.values())
            number = 1
            while f"HIDDEN_{number}" in used:
                number += 1
            self.names[text] = f"HIDDEN_{number}"
        return self.names[text]

    def typed(self, text):
        """Note the secrets a person typed: ``hide`` takes them out of every
        text from then on."""
        for found in TYPED.finditer(text):
            value = found["a"] or found["b"] or found["c"]
            # A short word of Korean after a colon is a word, not a secret.
            if len(value) >= 3 and not re.fullmatch(r"[가-힣]+|HIDDEN_\d+", value):
                self.name(value)

    def hide(self, text):
        self.taken |= set(PLACEHOLDER.findall(text))
        for secret, name in sorted(self.names.items(), key=lambda p: -len(p[0])):
            if not occurs(secret, text):
                continue
            if len(secret) < SHORT:
                text = re.sub(
                    rf"(?<![A-Za-z0-9]){re.escape(secret)}(?![A-Za-z0-9])", name, text
                )
            else:
                text = text.replace(secret, name)
        # What this computer knows to be secret, however it is written.
        known = {*privacy.environment_secrets(), *privacy.profile_secrets()}
        known |= privacy._read
        spelled = sorted(
            {s for k in known if k and len(k) >= 3 for s in privacy.spellings(k) if s},
            key=len,
            reverse=True,
        )
        for secret in (*sorted(self.places, key=len, reverse=True), *spelled):
            if not occurs(secret, text):
                continue
            if len(secret) < SHORT:
                name = self.name(secret)
                text = re.sub(
                    rf"(?<![A-Za-z0-9]){re.escape(secret)}(?![A-Za-z0-9])", name, text
                )
            else:
                text = text.replace(secret, self.name(secret))
        for pattern in COMPILED:

            def replace(found):
                kept = found.groupdict().get("keep") or ""
                return kept + self.name(found["hide"])

            text = pattern.sub(replace, text)
        return text

    def strayed(self, value, stood):
        """Whether ``value``, of a reply, holds a hidden text which none of
        ``stood``, the values in its place before, has."""
        return any(
            occurs(original, text)
            and not any(occurs(original, was) for was in stood)
            for text in strings(value)
            for original in self.names
        )

    def restore(self, text):
        # The longest names first, so that HIDDEN_1 does not eat HIDDEN_12.
        for original, name in sorted(self.names.items(), key=lambda p: -len(p[1])):
            text = text.replace(name, original)
        return text


# Columns whose names say that their values are about a person.
PERSONAL_NAME = re.compile(
    r"(?i)e[-_ ]?mail|phone|mobile|(?<![a-z])tel(?![a-z])|contact|address"
    r"|(?<![a-z])addr(?![a-z])|ssn|resident|birth|passport|card_?(?:no|num)"
    r"|account|(?<![a-z])iban(?![a-z])|password|passwd|secret|token|api[-_ ]?key"
    r"|(?<![a-z])ip_?(?:addr|$)|(?:first|last|full|user|customer|client|member|owner)"
    r"[-_ ]?name|^name$"
    r"|(?<![a-z])(?:buyer|recipient|receiver|payer|sender|holder|patient|student|employee|author)"
    r"(?![a-z]|_?(?:id|no|type|count|status)(?![a-z]))"
    r"|(?:cust|user|emp|mem|client)_?nm(?![a-z])|(?<![a-z])zip(?![a-z])|postal|postcode"
    r"|이름|성명|성함|고객명|회원명|담당자|수령인|받는 ?(?:사람|분)|보내는 ?(?:사람|분)|이메일|메일|전화|휴대|연락처"
    r"|(?<![a-z])(?:manager|assignee|owner|salary|income|wages?|disease|symptom)(?![a-z])"
    r"|(?<![a-z])(?:sales_?)?rep(?![a-z])|diagnos"
    r"|담당|진단|병명|증상|처방|급여|연봉|월급|관리자"
    r"|수취인|주문자|구매자|작성자|신청자|예금주|대표자|보호자|환자명|학생명|직원명|사원명|우편 ?번호"
    r"|주소|주민|생년|생일|계좌|카드 ?번호|여권|비밀 ?번호|암호"
)
# The common family names of Korea, for a name of three or four syllables.
SURNAMES = set("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용")
TWO_SYLLABLES = ("남궁", "황보", "제갈", "선우", "서문", "독고", "사공")
# Endings of a state or an amount, which no given name has.
NOT_A_NAME = re.compile(r"(중|전|후|료|됨|건|액|율)$")
# A street with a number, or a town below a city or county.
ADDRESS = re.compile(
    r"[가-힣]+(?:로|길) ?\d+|[가-힣]+(?:시|도) [가-힣]+(?:시|군|구)(?![가-힣])"
    r"|[가-힣]+(?:시|군|구) [가-힣0-9]+(?:동|읍|면|리)(?![가-힣])"
    r"|(?i:\b\d+[A-Za-z]? (?:[A-Za-z'.-]+ ){1,4}(?:street|st|road|rd|avenue|ave|lane|ln|drive|dr|boulevard|blvd)\b)"
)


def korean_name(value):
    value = re.sub(r" ?(님|씨)$", "", value)
    if not re.fullmatch("[가-힣]{3,4}", value) or NOT_A_NAME.search(value):
        return False
    if len(value) == 4:
        return value.startswith(TWO_SYLLABLES)
    return value[0] in SURNAMES


# Words which column names are written with.
HEADER_WORDS = re.compile(
    r"(?i)(?<![a-z])(?:id|no|num|number|code|key|name|date|time|day|week|month|year"
    r"|amount|amt|qty|quantity|count|price|cost|total|sum|sales|revenue|rate|value"
    r"|status|state|type|kind|category|group|class|grade|level|score|unit|size|color"
    r"|city|region|country|area|store|branch|channel|source|target|url|zip|product"
    r"|item|order|customer|client|user|member|team|dept|department|manager|owner|rep"
    r"|salary|diagnosis|email|phone|mobile|address|title|description|note|memo"
    r"|comment|created|updated|paid|visit|visitors|stock|brand|age|gender|sex)s?(?![a-z])"
    r"|날짜|일자|일시|시간|시각|연도|년도|수량|개수|건수|횟수|인원|금액|가격|단가|합계|매출|비용"
    r"|번호|코드|구분|분류|유형|종류|상태|지역|도시|지점|매장|상품|제품|품목|고객|회원|주문|결제"
    r"|판매|구매|방문|등록|가입|접수|처리|발송|배송|담당|부서|직급|급여|연봉|진단|메모|비고|내용"
    r"|제목|등급|점수|여부|성별|나이|주소|전화|메일|이름|성명|액$|율$|률$|량$|명$|월$|별$"
)
# A person's name as a whole value or heading, written with a space.
SPACED_NAME = re.compile(
    r"(?:[A-Z][a-z'-]+(?: [A-Z]\.?)? [A-Z][a-z'-]+|[A-Z][A-Za-z'-]+, ?[A-Z][A-Za-z'-]+"
    r"|(?:[가-힣]{1,2}) [가-힣]{1,3})"
)


def spaced_name(value):
    if not SPACED_NAME.fullmatch(value):
        return False
    if not re.match("[가-힣]", value):
        return True
    family = value.split(" ")[0]
    return family in TWO_SYLLABLES or len(family) == 1 and family in SURNAMES


def header_like(name):
    """Whether a name reads as the heading of a column."""
    return bool(
        HEADER_WORDS.search(name)
        or re.fullmatch(r"[a-z][A-Za-z0-9_]*|\w*_\w*", name)
        # "주문 횟수", and not "김민수".
        or name.endswith("수") and not korean_name(name)
    )


def doubtful_row(names):
    """Whether a first row read as names may well be data."""
    names = [n.strip() for n in names if n.strip()]
    if not names:
        return False
    return not any(map(header_like, names)) or any(
        looks_secret(n) or ADDRESS.search(n)
        or not header_like(n) and (korean_name(n) or spaced_name(n))
        for n in names
    )


def personal(name, values):
    """Whether a column holds what should not leave this computer. ``values``
    are some of its texts. In doubt it does."""
    if PERSONAL_NAME.search(name):
        return True
    values = [v for v in values if v]
    if any(looks_secret(v) or ADDRESS.search(v) for v in values):
        return True
    different = set(values)
    if not different:
        return False
    korean = sum(map(korean_name, values))
    latin = sum(
        bool(re.fullmatch(r"[A-Z][a-z]+ [A-Z][a-z'-]+|[A-Z][a-z'-]+, [A-Z][a-z'-]+", v))
        for v in values
    )
    # Of fewer than three values, each has to look like a name.
    share = 0.8 if len(different) >= 3 else 1
    return korean >= share * len(values) or (
        len(different) >= 3 and latin >= share * len(values)
    )
