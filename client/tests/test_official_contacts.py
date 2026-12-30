"""The contact list admins edit, with the packaged list as fallback."""

from types import SimpleNamespace

import pytest

import rag_core.core.official_contacts as contacts_module


def _entry(**changes):
    return {
        "label": "測試市政府社會局",
        "aliases": ["測試市社會局"],
        "phone": "02-12345678",
        "extension": "123",
        "source_url": "https://www.test.gov.tw/contact",
        "checked_at": "2026-12-01",
        **changes,
    }


@pytest.fixture
def stored(monkeypatch):
    """A fake Firestore holding the one catalogue document."""
    rows = {}

    class Document:
        def get(self, transaction=None, timeout=None):
            return SimpleNamespace(exists="catalog" in rows, to_dict=lambda: rows.get("catalog"))

    transaction = SimpleNamespace(set=lambda ref, data: rows.__setitem__("catalog", data))
    database = SimpleNamespace(
        collection=lambda name: SimpleNamespace(document=lambda name: Document()),
        transaction=lambda: transaction,
    )
    monkeypatch.setattr(contacts_module, "get_business_db", lambda: database)
    monkeypatch.setattr(contacts_module.firestore, "transactional", lambda function: function)
    monkeypatch.setattr(contacts_module, "_stored_document", contacts_module._read_stored_document)
    contacts_module.invalidate_contact_catalog_cache()
    return rows


def test_packaged_list_is_used_until_an_admin_saves_one(stored):
    catalog = contacts_module.read_contact_catalog()
    assert catalog["source"] == "packaged" and catalog["revision"] == 0
    assert contacts_module.contact_catalog() == contacts_module.packaged_contact_catalog()


def test_saved_list_is_used_by_chat_and_bumps_the_revision(stored):
    saved = contacts_module.save_contact_catalog(
        {"contacts": [_entry()]}, "admin", expected_revision=0
    )
    assert saved["source"] == "firestore" and saved["revision"] == 1
    assert stored["catalog"]["updated_by"] == "admin"
    version, entries = contacts_module.contact_catalog()
    assert [entry.phone for entry in entries] == ["02-12345678"]
    assert version == saved["version"]
    assert "02-12345678 轉 123" in contacts_module.contact_prompt()


def test_stale_revision_is_rejected_and_nothing_is_written(stored):
    contacts_module.save_contact_catalog({"contacts": [_entry()]}, "admin", expected_revision=0)
    with pytest.raises(contacts_module.ContactsRevisionConflict):
        contacts_module.save_contact_catalog(
            {"contacts": [_entry(phone="02-87654321")]}, "admin", expected_revision=0
        )
    assert stored["catalog"]["contacts"][0]["phone"] == "02-12345678"


def test_reset_returns_to_the_packaged_list_and_keeps_counting(stored):
    contacts_module.save_contact_catalog({"contacts": [_entry()]}, "admin", expected_revision=0)
    reset = contacts_module.reset_contact_catalog(expected_revision=1)
    assert reset["source"] == "packaged" and reset["revision"] == 2
    assert contacts_module.contact_catalog() == contacts_module.packaged_contact_catalog()


@pytest.mark.parametrize(
    "changes",
    [
        {"phone": "12345"},
        {"phone": "0912345678"},
        {"extension": "12a"},
        {"source_url": "https://example.com/contact"},
        {"source_url": "http://www.test.gov.tw/contact"},
        {"checked_at": "yesterday"},
        {"label": ""},
        {"aliases": "測試"},
    ],
)
def test_invalid_entries_are_refused(stored, changes):
    with pytest.raises(ValueError):
        contacts_module.save_contact_catalog(
            {"contacts": [_entry(**changes)]}, "admin", expected_revision=0
        )
    assert "catalog" not in stored


def test_duplicate_numbers_and_empty_lists_are_refused(stored):
    for contacts in ([], [_entry(), _entry(label="另一個")]):
        with pytest.raises(ValueError):
            contacts_module.save_contact_catalog(
                {"contacts": contacts}, "admin", expected_revision=0
            )


def test_read_outage_keeps_the_last_good_list(stored, monkeypatch):
    contacts_module.save_contact_catalog({"contacts": [_entry()]}, "admin", expected_revision=0)
    saved = contacts_module.contact_catalog()

    def unavailable():
        raise RuntimeError("down")

    monkeypatch.setattr(contacts_module, "_stored_document", unavailable)
    contacts_module._cached_at = 0.0
    assert contacts_module.contact_catalog() == saved
    contacts_module.invalidate_contact_catalog_cache()
    assert contacts_module.contact_catalog() == contacts_module.packaged_contact_catalog()


def test_agency_names_are_saved_with_the_list_and_used_by_chat(stored):
    names = [{"region": "臺中市", "wrong": ["勞工處"], "correct": "勞工局"}]
    saved = contacts_module.save_contact_catalog(
        {"contacts": [_entry()], "agency_names": names}, "admin", expected_revision=0
    )
    assert saved["agency_names"] == names
    assert [name.correct for name in contacts_module.agency_names()] == ["勞工局"]
    prompt = contacts_module.contact_prompt()
    assert "臺中市：正確名稱「勞工局」；禁止使用：勞工處" in prompt
    assert "強制規定" in prompt


def test_a_list_saved_without_agency_names_keeps_the_packaged_table(stored):
    stored["catalog"] = {"version": "2026-12-01", "contacts": [_entry()], "revision": 1}
    contacts_module.invalidate_contact_catalog_cache()
    assert contacts_module.agency_names() == contacts_module.packaged_agency_names()
    assert contacts_module.read_contact_catalog()["agency_names"][0]["region"] == "屏東縣"


@pytest.mark.parametrize(
    "names,message",
    [
        ([{"region": "屏東縣", "wrong": ["社會處"], "correct": "社會處"}], "cannot be the correct"),
        ([{"region": "Pingtung", "wrong": ["社會局"], "correct": "社會處"}], "region must be"),
        ([{"region": "屏東縣", "wrong": [], "correct": "社會處"}], "wrong must list"),
        (
            [
                {"region": "屏東縣", "wrong": ["社會局"], "correct": "社會處"},
                {"region": "屏東", "wrong": ["社會局"], "correct": "社會處"},
            ],
            "only once per region",
        ),
    ],
)
def test_invalid_agency_names_are_rejected(stored, names, message):
    with pytest.raises(ValueError, match=message):
        contacts_module.save_contact_catalog(
            {"contacts": [_entry()], "agency_names": names}, "admin", expected_revision=0
        )
