"""
性騷擾防治智能 AI — PII 匿名化模組
在請求傳送給 AI 模型前，移除或遮蓋個人識別資訊（PII）以保護使用者隱私。

支援的 PII 類型（中英文）：
- 台灣手機號碼 / 市話
- 電子郵件地址
- 身份證字號
- 信用卡號
- IP 位址

角色、行為、場所、日期及法條不是識別資訊。姓名只在語境明確時遮罩（自我介紹、
「主管／同事／老師＋姓名」、「姓名＋先生／經理…」），不以單獨出現的姓氏字或關鍵詞遮罩，
以免把一般詞彙（例如「高中生」「高興」）當成姓名。
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from rag_core.core import name_ner

# ── PII 規則定義 ─────────────────────────────────────────────────────────────


@dataclass
class PIIRule:
    """單一 PII 偵測規則。"""

    name: str
    pattern: re.Pattern[str]
    replacement: str
    should_mask: Callable[[re.Match[str], str], bool] | None = None
    # Replace only this named group, keeping the surrounding context words.
    group: str | None = None


def _mask_card_candidate(match: re.Match[str], text: str) -> bool:
    """Preserve an unambiguous pair of compact calendar dates, not arbitrary IDs."""
    prefix = text[max(0, match.start() - 16) : match.start()]
    if re.search(r"(?:信用卡|卡號|card(?:\s+number)?)\s*[:：]?\s*$", prefix, re.I):
        return True
    dates = re.fullmatch(r"((?:19|20)\d{6})[-\s]((?:19|20)\d{6})", match.group())
    if dates is None:
        return True
    try:
        for compact in dates.groups():
            date(int(compact[:4]), int(compact[4:6]), int(compact[6:8]))
    except ValueError:
        return True
    return False


def _mask_ip_candidate(match: re.Match[str], text: str) -> bool:
    """A dotted section/version number is not an IP address in document context."""
    prefix = text[max(0, match.start() - 24) : match.start()]
    suffix = text[match.end() : match.end() + 16]
    if re.search(r"(?:IPv?4?|IP位址|IP地址|網路位址|主機位址|來源位址)\s*[:：]?\s*$", prefix, re.I):
        return True
    document_label = r"(?:小節|章節|條款|段落|編號|條目|版本|版號)"
    if re.search(document_label + r"\s*[:：]?\s*$", prefix):
        return False
    return not re.match(r"\s*(?:小節|章節|條款|段落|版本|版號|節|章|款|項)", suffix)


_SURNAMES = (
    "王李張劉陳楊黃趙吳周徐孫馬朱胡林郭何高羅鄭梁謝宋唐許韓鄧曹彭曾蕭田董潘袁葉程蘇魏呂丁任沈姚盧"
    "姜崔鐘鍾譚陸汪范金石廖賴侯戴江白余游顧孟秦尹薛段麥簡柳龔杜溫方柯洪蔡施詹龐鄒錢歐池邱丘涂卓湯"
    "傅鄭顏藍俞康黎翁紀萬連巫殷于"
)
_NAME = rf"(?P<name>(?:歐陽|司馬|[{_SURNAMES}])[\u4e00-\u9fff]{{1,2}})"
_NAME_END = r"[\s，。！？、；：,.!?」]"
_ROLES = "主管|同事|老師|教授|經理|同學|對方|老闆|學長|學姐|學弟|學妹|室友|鄰居|客戶|組長|主任|上司|長官|助教|教官"
# Words that start with a surname character but are ordinary vocabulary.
_NOT_NAMES = re.compile(
    r"^(?:高中|高職|高層|高興|高度|高級|高峰|金融|白天|白色|黃色|紅色|方面|方式|方法|周末|周圍|馬上|程式|任何|"
    r"許多|石油|田徑|田野|江湖|林業|何時|何況|任職|任務|任意|魏晉|連續|連結|金額|金錢|方案|方向|白領|"
    r"程度|程序|謝謝|唐突|余下|萬一|萬分|于是|高一|高二|高三|高年|高低|寶貝|親愛|"
    r"陳述|陳情|陳報|陳列|陳設|陳舊|陳年|曾經|曾是|施行|施暴|施壓|施加|張貼|周遭|周到|林立|"
    r"簡單|簡直|簡訊|簡介|溫柔|溫和|溫度|洪水|葉子|康復|游泳|宋朝|唐朝)"
)
_NOT_NAME_ENDINGS = re.compile(r"[生師員者人長工族職業界]$")


def _plausible_name(match: re.Match[str], text: str) -> bool:
    name = match.group("name")
    return not (_NOT_NAMES.match(name) or _NOT_NAME_ENDINGS.search(name))


_RULES: list[PIIRule] = [
    PIIRule(
        name="taiwan_mobile",
        pattern=re.compile(r"(?<![A-Za-z0-9])09\d{2}[-\s]?\d{3}[-\s]?\d{3}(?![A-Za-z0-9])"),
        replacement="[手機號碼]",
    ),
    PIIRule(
        name="taiwan_phone",
        pattern=re.compile(
            r"(?<![A-Za-z0-9])(?:\(0[2-8]\d?\)\s*|0[2-8]\d?[-\s]?)\d{3,4}[-\s]?\d{4}(?![A-Za-z0-9])"
        ),
        replacement="[電話號碼]",
    ),
    PIIRule(
        name="email",
        pattern=re.compile(
            r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@"
            r"[A-Za-z0-9.\-]+\.[A-Za-z]{2,}(?![A-Za-z0-9.\-])"
        ),
        replacement="[電子郵件]",
    ),
    PIIRule(
        name="taiwan_id",
        pattern=re.compile(r"(?<![A-Za-z0-9])[A-Z][12]\d{8}(?![A-Za-z0-9])"),
        replacement="[身份證號]",
    ),
    PIIRule(
        name="credit_card",
        pattern=re.compile(r"(?<![A-Za-z0-9])(?:\d{4}[-\s]?){3}\d{4}(?![A-Za-z0-9])"),
        replacement="[信用卡號]",
        should_mask=_mask_card_candidate,
    ),
    PIIRule(
        name="ipv4",
        pattern=re.compile(
            r"(?<![A-Za-z0-9.])(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}"
            r"(?:25[0-5]|2[0-4]\d|[01]?\d\d?)(?![A-Za-z0-9.])"
        ),
        replacement="[IP位址]",
        should_mask=_mask_ip_candidate,
    ),
    PIIRule(
        name="person_name",
        pattern=re.compile(
            rf"(?:我叫|我是|名叫|名字是|名字叫|姓名是|姓名為|本人是|本人叫|他叫|她叫|對方叫|那個人叫)\s*{_NAME}(?={_NAME_END}|$)"
        ),
        replacement="[姓名]",
        should_mask=_plausible_name,
        group="name",
    ),
    PIIRule(
        name="person_name",
        pattern=re.compile(
            rf"(?:{_ROLES})\s*{_NAME}"
            rf"(?=說|在|的|傳|寄|一直|跟|和|對|把|要|又|曾|還|都|常|就|昨天|今天|每|有|會|問|叫|約|是|也|先生|小姐|{_NAME_END}|$)"
        ),
        replacement="[姓名]",
        should_mask=_plausible_name,
        group="name",
    ),
    PIIRule(
        name="person_name",
        pattern=re.compile(
            rf"{_NAME}(?=先生|小姐|女士|經理|主任|教授|組長|董事長|老闆|主管|課長|科長|助理)"
        ),
        replacement="[姓名]",
        should_mask=_plausible_name,
        group="name",
    ),
    PIIRule(
        name="person_name",
        pattern=re.compile(
            rf"(?:我叫|我是|名叫|(?:{_ROLES}))\s*(?P<name>[A-Z][a-z]{{2,11}})(?![A-Za-z])"
        ),
        replacement="[姓名]",
        group="name",
    ),
]


# ── 匿名化結果 ───────────────────────────────────────────────────────────────


@dataclass
class AnonymizationResult:
    """匿名化結果，保留原文與處理後文字的對照。"""

    original: str
    anonymized: str
    detected_types: list[str] = field(default_factory=list)

    @property
    def was_modified(self) -> bool:
        return self.original != self.anonymized


# ── 本機 NER 補強層（模型不在時自動略過）──────────────────────────────────────


def _is_surname(char: str) -> bool:
    return char in _SURNAMES


def _is_common_word(chunk: str) -> bool:
    return bool(_NOT_NAMES.match(chunk) or _NOT_NAME_ENDINGS.search(chunk))


def _extra_name_spans(
    text: str, known: list[tuple[int, int]], ner: bool | None = None
) -> list[tuple[int, int]]:
    """NER names plus every other occurrence of a name already found (full or given name)."""
    seeds = [*known, *name_ner.find_names(text, _is_surname, _is_common_word, ner)]
    if not seeds:
        return []
    needles: set[str] = set()
    for start, end in seeds:
        name = text[start:end]
        needles.add(name)
        if len(name) == 3 and name[0] in _SURNAMES:
            needles.add(name[1:])
    spans = {(s, e) for s, e in seeds}
    for needle in needles:
        for found in re.finditer(re.escape(needle), text):
            spans.add(found.span())
    merged: list[tuple[int, int]] = []
    for span in sorted(spans):
        if merged and span[0] < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], span[1]))
        else:
            merged.append(span)
    return merged


# ── 主要匿名化函式 ───────────────────────────────────────────────────────────


def anonymize(
    text: str, rules: list[PIIRule] | None = None, *, ner: bool | None = None
) -> AnonymizationResult:
    """
    對輸入文字執行 PII 匿名化。

    Args:
        text: 原始使用者輸入
        rules: 自訂 PII 規則（預設使用內建規則集）
        ner: 是否使用本機姓名 NER（None 時看環境變數）

    Returns:
        AnonymizationResult 包含匿名化後的文字及偵測到的 PII 類型清單
    """
    active_rules = rules if rules is not None else _RULES
    result = text
    detected: list[str] = []

    if rules is None:
        known = [(s, e) for n, s, e in mask_spans(text, _RULES) if n == "person_name"]
        spans = _extra_name_spans(text, known, ner)
        if spans:
            for start, end in reversed(spans):
                result = result[:start] + "[姓名]" + result[end:]
            detected.append("person_name")

    for rule in active_rules:
        source = result

        def replacement(match, rule=rule, source=source):
            if rule.should_mask is not None and not rule.should_mask(match, source):
                return match.group()
            if rule.group is None:
                return rule.replacement
            whole, start = match.group(), match.start()
            return (
                whole[: match.start(rule.group) - start]
                + rule.replacement
                + whole[match.end(rule.group) - start :]
            )

        new_result = rule.pattern.sub(replacement, result)
        if new_result != result:
            detected.append(rule.name)
            result = new_result

    return AnonymizationResult(
        original=text,
        anonymized=result,
        detected_types=detected,
    )


def mask_spans(
    text: str, rules: list[PIIRule] | None = None, *, ner: bool | None = None
) -> list[tuple[str, int, int]]:
    """Positions (code-point offsets) that anonymize() would mask; never the values."""
    spans: list[tuple[str, int, int]] = []
    for rule in rules if rules is not None else _RULES:
        for match in rule.pattern.finditer(text):
            if rule.should_mask is not None and not rule.should_mask(match, text):
                continue
            start, end = match.span(rule.group) if rule.group else match.span()
            if any(start < e and s < end for _, s, e in spans):
                continue
            spans.append((rule.name, start, end))
    if rules is None:
        known = [(s, e) for n, s, e in spans if n == "person_name"]
        for start, end in _extra_name_spans(text, known, ner):
            if not any(start < e and s < end for n, s, e in spans if n != "person_name"):
                spans = [
                    x
                    for x in spans
                    if not (x[0] == "person_name" and start <= x[1] and x[2] <= end)
                ]
                spans.append(("person_name", start, end))
    return sorted(spans, key=lambda span: span[1])
