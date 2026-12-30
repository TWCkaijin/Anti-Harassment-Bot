"""Checked public telephone entries: the packaged call-support list, or the admin's copy.

Administrators edit the list in Firestore (`official_contacts/catalog`). Until one is
saved, and whenever the stored copy cannot be read, the packaged `contacts.json` is used.
"""

import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from firebase_admin import firestore

from rag_core.core.chat_response import validate_action_url
from rag_core.core.logger import get_logger
from rag_core.firestore_clients import get_business_db

logger = get_logger(__name__)

_CATALOG = Path(__file__).resolve().parents[1] / "skills" / "call-support" / "contacts.json"
CONTACTS_COLLECTION = "official_contacts"
CONTACTS_DOCUMENT = "catalog"
CONTACTS_CACHE_TTL_SECONDS = 60
MAX_CONTACTS = 200
MAX_ALIASES = 20
MAX_AGENCY_NAMES = 50
MAX_WRONG_NAMES = 10
_CONTACT = re.compile(r"電話|總機|專線|號碼|分機")
_CORRECTION = re.compile(r"更正|說錯|錯了|不對|應該是|才對")
_DECLARATION = re.compile(r"(?:電話|總機|專線|號碼)(?:號碼)?\s*(?:是|為|[:：])")
_REFERENCE = re.compile(r"剛剛|剛才|上一輪|你說的|你提供的|那[支個組]|更正")
_REQUEST = re.compile(r"給我|提供|請問|想知道|我想查|查詢|多少|幾號|是什麼|怎麼打")
_NUMBER = re.compile(r"\[電話號碼\]|(?:0\d[\d ()-]{6,}\d)|(?<!\d)\d{3,}(?!\d)")
_AGENCY_DETAIL = re.compile(r"(?:的)?[\u3400-\u9fff]{0,6}(?:局|科|處|中心|承辦人|個人|手機)")


@dataclass(frozen=True)
class OfficialContact:
    label: str
    aliases: tuple[str, ...]
    phone: str
    extension: str | None
    source_url: str
    checked_at: str

    def public_dict(self) -> dict[str, Any]:
        return {**asdict(self), "aliases": list(self.aliases)}


@dataclass(frozen=True)
class AgencyName:
    """A local office's correct name, and the names the model confuses it with.

    The wrong names are only rewritten after the region, e.g. 屏東縣政府社會局.
    """

    region: str
    wrong: tuple[str, ...]
    correct: str

    def public_dict(self) -> dict[str, Any]:
        return {**asdict(self), "wrong": list(self.wrong)}


class ContactsRevisionConflict(ValueError):
    pass


def _text(entry, key, limit):
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f"{key} must be a non-empty string of at most {limit} characters")
    return value.strip()


def _parse_contact(entry: Any, index: int) -> OfficialContact:
    where = f"Contact {index + 1}"
    if not isinstance(entry, dict):
        raise ValueError(f"{where} must be an object")
    try:
        label = _text(entry, "label", 80)
        phone = _text(entry, "phone", 20)
        source_url = _text(entry, "source_url", 500)
        checked_at = _text(entry, "checked_at", 10)
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from None
    aliases = entry.get("aliases", [])
    if not isinstance(aliases, list) or len(aliases) > MAX_ALIASES:
        raise ValueError(f"{where}: aliases must be a list of at most {MAX_ALIASES} names")
    cleaned_aliases = []
    for alias in aliases:
        if not isinstance(alias, str) or not alias.strip() or len(alias.strip()) > 40:
            raise ValueError(f"{where}: each alias must be 1 to 40 characters")
        if alias.strip() not in cleaned_aliases:
            cleaned_aliases.append(alias.strip())
    extension = entry.get("extension")
    if isinstance(extension, str):
        extension = extension.strip() or None
    if not re.fullmatch(r"(?:\d{3,4}|0\d{1,3}-\d{6,8})", phone):
        raise ValueError(f"{where}: phone must look like 113 or 08-7320415")
    if extension is not None and not (
        isinstance(extension, str) and re.fullmatch(r"\d{1,6}", extension)
    ):
        raise ValueError(f"{where}: extension must be 1 to 6 digits")
    parsed = urlsplit(validate_action_url(source_url))
    if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".gov.tw"):
        raise ValueError(f"{where}: source_url must be an https .gov.tw page")
    try:
        date.fromisoformat(checked_at)
    except ValueError:
        raise ValueError(f"{where}: checked_at must be a date such as 2026-11-20") from None
    return OfficialContact(label, tuple(cleaned_aliases), phone, extension, source_url, checked_at)


def _parse_agency_name(entry: Any, index: int) -> AgencyName:
    where = f"Agency name {index + 1}"
    if not isinstance(entry, dict):
        raise ValueError(f"{where} must be an object")
    try:
        region = _text(entry, "region", 10)
        correct = _text(entry, "correct", 30)
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from None
    if not re.fullmatch(r"[\u3400-\u9fff]{2,10}", region):
        raise ValueError(f"{where}: region must be a county or city name such as 屏東縣")
    wrong = entry.get("wrong")
    if not isinstance(wrong, list) or not 1 <= len(wrong) <= MAX_WRONG_NAMES:
        raise ValueError(f"{where}: wrong must list 1 to {MAX_WRONG_NAMES} names")
    cleaned = []
    for name in wrong:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30:
            raise ValueError(f"{where}: each wrong name must be 1 to 30 characters")
        if name.strip() == correct:
            raise ValueError(f"{where}: a wrong name cannot be the correct name")
        if name.strip() not in cleaned:
            cleaned.append(name.strip())
    return AgencyName(region, tuple(cleaned), correct)


def parse_agency_names(data: Any) -> tuple[AgencyName, ...]:
    """Validate the agency name table; same rules for the packaged and stored copies."""
    if not isinstance(data, list) or len(data) > MAX_AGENCY_NAMES:
        raise ValueError(f"Agency names must be a list of at most {MAX_AGENCY_NAMES} entries")
    names = tuple(_parse_agency_name(entry, index) for index, entry in enumerate(data))
    pairs = [(region_core(name.region), wrong) for name in names for wrong in name.wrong]
    if len(pairs) != len(set(pairs)):
        raise ValueError("Each wrong name may be listed only once per region")
    return names


def region_core(region: str) -> str:
    """屏東縣 and 屏東 name the same place; the suffix is matched separately."""
    return re.sub(r"(?:縣|市)$", "", region) or region


def parse_contact_catalog(data: Any) -> tuple[str, tuple[OfficialContact, ...]]:
    """Validate a whole list; the same rules apply to the packaged and stored copies."""
    if not isinstance(data, dict) or not isinstance(data.get("contacts"), list):
        raise ValueError("Contact list must be an object with a contacts array")
    version = data.get("version")
    if not isinstance(version, str):
        raise ValueError("Contact list version must be a date")
    date.fromisoformat(version)
    if not data["contacts"] or len(data["contacts"]) > MAX_CONTACTS:
        raise ValueError(f"Contact list must hold 1 to {MAX_CONTACTS} entries")
    entries = tuple(_parse_contact(entry, index) for index, entry in enumerate(data["contacts"]))
    keys = [(entry.phone, entry.extension) for entry in entries]
    if len(keys) != len(set(keys)):
        raise ValueError("Each phone and extension may be listed only once")
    return version, entries


@lru_cache(maxsize=1)
def _packaged_document() -> dict[str, Any]:
    return json.loads(_CATALOG.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def packaged_contact_catalog() -> tuple[str, tuple[OfficialContact, ...]]:
    return parse_contact_catalog(_packaged_document())


@lru_cache(maxsize=1)
def packaged_agency_names() -> tuple[AgencyName, ...]:
    return parse_agency_names(_packaged_document().get("agency_names", []))


def _stored_agency_names(stored: dict[str, Any] | None) -> tuple[AgencyName, ...]:
    # A list saved before the table existed keeps the packaged table.
    if stored is None or "agency_names" not in stored:
        return packaged_agency_names()
    return parse_agency_names(stored["agency_names"])


def _catalog_ref():
    return get_business_db().collection(CONTACTS_COLLECTION).document(CONTACTS_DOCUMENT)


def _read_stored_document() -> dict[str, Any]:
    """The stored document: a saved list, a reset marker, or {} when never written."""
    snapshot = _catalog_ref().get(timeout=5.0)
    return (snapshot.to_dict() or {}) if snapshot.exists else {}


def _stored_document() -> dict[str, Any]:
    # Separate from the reader so the test suite can keep every test offline.
    return _read_stored_document()


def _saved_list(document: dict[str, Any]) -> dict[str, Any] | None:
    return document if "contacts" in document and not document.get("reset") else None


_cached: tuple[tuple[str, tuple[OfficialContact, ...]], tuple[AgencyName, ...]] | None = None
_cached_at = 0.0


def invalidate_contact_catalog_cache() -> None:
    global _cached, _cached_at
    _cached, _cached_at = None, 0.0


def _catalog_state():
    global _cached, _cached_at
    now = monotonic()
    if _cached is not None and now - _cached_at < CONTACTS_CACHE_TTL_SECONDS:
        return _cached
    try:
        stored = _saved_list(_stored_document())
        catalog = parse_contact_catalog(stored) if stored else packaged_contact_catalog()
        state = (catalog, _stored_agency_names(stored))
    except Exception as exc:
        # Never answer with no list at all: keep the last good copy, or the packaged one.
        logger.warning("Failed to load official contacts: %s", type(exc).__name__)
        state = _cached or (packaged_contact_catalog(), packaged_agency_names())
    _cached, _cached_at = state, now
    return state


def contact_catalog() -> tuple[str, tuple[OfficialContact, ...]]:
    """Return (version, entries) from the admin's list, else the packaged one."""
    return _catalog_state()[0]


def agency_names() -> tuple[AgencyName, ...]:
    """The agency name table from the admin's list, else the packaged one."""
    return _catalog_state()[1]


def read_contact_catalog() -> dict[str, Any]:
    """The list as the admin console shows it, with its revision for If-Match."""
    document = _stored_document()
    stored = _saved_list(document)
    version, entries = parse_contact_catalog(stored) if stored else packaged_contact_catalog()
    return {
        "version": version,
        "contacts": [entry.public_dict() for entry in entries],
        "agency_names": [name.public_dict() for name in _stored_agency_names(stored)],
        "revision": int(document.get("revision", 0)),
        "source": "firestore" if stored else "packaged",
        "updated_at": _timestamp(document.get("updated_at")) if stored else None,
        "updated_by": document.get("updated_by") if stored else None,
    }


def _timestamp(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _write_catalog(document: dict[str, Any] | None, expected_revision: int) -> None:
    reference = _catalog_ref()

    @firestore.transactional
    def write(transaction):
        snapshot = reference.get(transaction=transaction)
        revision = int(((snapshot.to_dict() or {}) if snapshot.exists else {}).get("revision", 0))
        if revision != expected_revision:
            raise ContactsRevisionConflict("Contact list changed; reload before saving")
        if document is None:
            # Back to the packaged list. Keep the revision counting up so an old
            # draft cannot be saved over the reset.
            transaction.set(
                reference,
                {"revision": revision + 1, "reset": True, "updated_at": firestore.SERVER_TIMESTAMP},
            )
        else:
            transaction.set(reference, {**document, "revision": revision + 1})

    write(get_business_db().transaction())
    invalidate_contact_catalog_cache()


def save_contact_catalog(
    payload: Any, updated_by: str, *, expected_revision: int
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")
    today = datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
    _, entries = parse_contact_catalog({"version": today, "contacts": payload.get("contacts")})
    names = (
        parse_agency_names(payload["agency_names"])
        if "agency_names" in payload
        else packaged_agency_names()
    )
    _write_catalog(
        {
            "version": today,
            "contacts": [entry.public_dict() for entry in entries],
            "agency_names": [name.public_dict() for name in names],
            "updated_by": updated_by,
            "updated_at": firestore.SERVER_TIMESTAMP,
        },
        expected_revision,
    )
    return read_contact_catalog()


def reset_contact_catalog(*, expected_revision: int) -> dict[str, Any]:
    _write_catalog(None, expected_revision)
    return read_contact_catalog()


def _named_contacts(text: str, *, match_short_codes=True) -> list[OfficialContact]:
    matches = []
    for entry in contact_catalog()[1]:
        for alias in entry.aliases:
            if alias.isdecimal():
                if not match_short_codes:
                    continue
                pattern = rf"(?<![\d-]){re.escape(alias)}(?![\d-])"
                match = re.search(pattern, text)
            else:
                match = re.search(re.escape(alias), text)
            if match:
                matches.append((match.start(), match.end(), entry))
    # Prefer the specific unit when its name contains its parent (e.g. 市政府勞工局).
    return list(
        dict.fromkeys(
            entry
            for start, end, entry in matches
            if not any(
                other_start <= start and other_end >= end and other_end - other_start > end - start
                for other_start, other_end, _ in matches
            )
            and not (
                text[start:end] in {"高雄市政府", "高雄市府"} and _AGENCY_DETAIL.match(text[end:])
            )
        )
    )


def _contact_only_request(text: str) -> bool:
    if not _CONTACT.search(text):
        return False
    return bool(
        _REQUEST.search(text)
        or re.fullmatch(r"[\u3400-\u9fff\d\s]{2,40}(?:電話|總機|專線|號碼)[?。]?", text.strip())
    )


def official_contact_reply(
    message: str, history: list[dict] | None, language: str = "zh-TW"
) -> tuple[str, list[dict]] | None:
    """Resolve direct requests and phone corrections without using user-supplied digits."""
    message = unicodedata.normalize("NFKC", message)
    has_topic = bool(_CONTACT.search(message))
    has_number = bool(_NUMBER.search(message))
    refers_back = bool(_REFERENCE.search(message))
    is_correction = bool(
        (_CORRECTION.search(message) and (has_topic or has_number or refers_back))
        or (_DECLARATION.search(message) and has_number)
    )
    entries = (
        _named_contacts(message, match_short_codes=not is_correction)
        if has_topic or _REQUEST.search(message)
        else []
    )
    # A phone correction may refer only to the last public contact request.
    if (
        is_correction
        and not entries
        and refers_back
        and not re.search(
            r"(?:縣|市)(?:政府|府)|(?:勞工|社會|教育)局|我的|我本人|私人|手機", message
        )
    ):
        previous = next(
            (item.get("content") for item in reversed(history or []) if item.get("role") == "user"),
            None,
        )
        if isinstance(previous, str):
            previous = unicodedata.normalize("NFKC", previous)
            if _contact_only_request(previous) or (
                _DECLARATION.search(previous) and _NUMBER.search(previous)
            ):
                entries = _named_contacts(previous)
    if not entries or not (
        is_correction
        or _contact_only_request(message)
        or (_REQUEST.search(message) and not has_topic and len(message) <= 20)
    ):
        return None
    # Keep mixed requests on the main answer path.
    if not is_correction and re.search(
        r"(?:還想|順便|另外|以及|並且|怎麼申訴|如何申訴|算性騷擾)", message
    ):
        return None

    contacts = entries[:2]
    en = language == "en"
    lines = [
        f"From the officially published contact details (checked {contacts[0].checked_at}):"
        if en
        else f"依官方公布的聯絡資料（核對日期：{contacts[0].checked_at}）："
    ]
    actions = []
    if is_correction:
        lines.insert(
            0,
            "The correction you gave has not been verified; please rely on the official details below."
            if en
            else "您提供的更正未經核對，請以下列官方資料為準。",
        )
    for entry in contacts:
        extension = (
            (f" ext. {entry.extension}" if en else f" 轉 {entry.extension}")
            if entry.extension
            else ""
        )
        lines.append(f"- {entry.label}{': ' if en else '：'}{entry.phone}{extension}")
        actions.append(
            {
                "action": "tel",
                "phone_number": entry.phone,
                "label": f"Call {entry.label}" if en else f"撥打{entry.label}",
            }
        )
    if len({entry.source_url for entry in contacts}) == 1:
        actions.append(
            {
                "action": "url",
                "url": contacts[0].source_url,
                "label": "View official contact details" if en else "查看官方聯絡資訊",
            }
        )
    return "\n".join(lines), actions


def contact_prompt() -> str:
    """The checked numbers, given to the model so it has no reason to invent one.

    Answer validation removes any other number, so a reply that names an office
    without one of these numbers simply names the office.
    """
    version, entries = contact_catalog()
    lines = [
        f"已核對的公部門聯絡電話（核對日期 {version}）。回覆需要電話時，只能逐字使用下列號碼與分機；"
        "其他機關只寫機關名稱，請使用者以該機關官方網站公布的聯絡資訊為準。"
        "不要憑記憶或推測補號碼，也不要寫「示例號碼」「xxxx」之類的假號碼。"
    ]
    for entry in entries:
        extension = f" 轉 {entry.extension}" if entry.extension else ""
        lines.append(f"- {entry.label}：{entry.phone}{extension}")
    names = agency_names()
    if names:
        lines.append(
            "【強制規定：機關名稱】以下規定必須嚴格遵守，不得違反。"
            "提到下列縣市的機關時，一律逐字使用「正確名稱」；嚴禁寫出「禁止使用」中的任何名稱，"
            "也不得寫成正確名稱「原為」「舊稱」「前身為」禁止名稱，或把兩者並列、加註括號。"
            "使用者用了禁止名稱時，直接以正確名稱回答，不必重述錯誤名稱。"
        )
        for name in names:
            wrong = "、".join(name.wrong)
            lines.append(f"- {name.region}：正確名稱「{name.correct}」；禁止使用：{wrong}")
    lines.append(
        "職場性騷擾依性別平等工作法由地方勞動主管機關受理，一般性騷擾依性騷擾防治法由地方社會福利主管機關受理。"
    )
    return "\n".join(lines)
