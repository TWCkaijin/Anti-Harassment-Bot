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
def packaged_contact_catalog() -> tuple[str, tuple[OfficialContact, ...]]:
    return parse_contact_catalog(json.loads(_CATALOG.read_text(encoding="utf-8")))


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


_cached: tuple[str, tuple[OfficialContact, ...]] | None = None
_cached_at = 0.0


def invalidate_contact_catalog_cache() -> None:
    global _cached, _cached_at
    _cached, _cached_at = None, 0.0


def contact_catalog() -> tuple[str, tuple[OfficialContact, ...]]:
    """Return (version, entries) from the admin's list, else the packaged one."""
    global _cached, _cached_at
    now = monotonic()
    if _cached is not None and now - _cached_at < CONTACTS_CACHE_TTL_SECONDS:
        return _cached
    try:
        stored = _saved_list(_stored_document())
        catalog = parse_contact_catalog(stored) if stored else packaged_contact_catalog()
    except Exception as exc:
        # Never answer with no list at all: keep the last good copy, or the packaged one.
        logger.warning("Failed to load official contacts: %s", type(exc).__name__)
        catalog = _cached or packaged_contact_catalog()
    _cached, _cached_at = catalog, now
    return catalog


def read_contact_catalog() -> dict[str, Any]:
    """The list as the admin console shows it, with its revision for If-Match."""
    document = _stored_document()
    stored = _saved_list(document)
    version, entries = parse_contact_catalog(stored) if stored else packaged_contact_catalog()
    return {
        "version": version,
        "contacts": [entry.public_dict() for entry in entries],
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
    _write_catalog(
        {
            "version": today,
            "contacts": [entry.public_dict() for entry in entries],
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
    lines.append(
        "機關名稱：屏東縣政府受理一般性騷擾申訴的是「社會處」（不是社會局），"
        "勞動主管機關是「勞動暨青年發展處」（不是勞工局或勞工處）；社會局、勞工局是高雄市政府的單位。"
        "職場性騷擾依性別平等工作法由地方勞動主管機關受理，一般性騷擾依性騷擾防治法由地方社會福利主管機關受理。"
    )
    return "\n".join(lines)
