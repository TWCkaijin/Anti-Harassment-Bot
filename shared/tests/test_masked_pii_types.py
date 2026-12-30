from rag_core.chat.models import ChatRequest
from rag_core.chat.payloads import masked_pii_types


def test_reports_kinds_without_values():
    req = ChatRequest(message="我的手機 0912345678，信箱 a@b.com", history=[])
    kinds = masked_pii_types(req, True)
    assert "taiwan_mobile" in kinds and "email" in kinds
    assert all("0912" not in kind for kind in kinds)


def test_empty_when_masking_did_not_run():
    req = ChatRequest(message="我的手機 0912345678", history=[])
    assert masked_pii_types(req, False) == []


def test_masked_pii_returns_positions_only():
    from rag_core.chat.payloads import masked_pii

    message = "手機 0912345678，信箱 a@b.com"
    items = masked_pii(ChatRequest(message=message, history=[]), True)
    assert items == [
        {"type": "taiwan_mobile", "field": "message", "start": 3, "end": 13},
        {"type": "email", "field": "message", "start": 17, "end": 24},
    ]
    assert all("value" not in item for item in items)
    assert [message[i["start"] : i["end"]] for i in items] == ["0912345678", "a@b.com"]
    assert masked_pii(ChatRequest(message=message, history=[]), False) == []


def test_masked_pii_includes_the_summary_it_masked():
    # Seen on dev-preview: only the summary was masked, so the dialog listed nothing.
    from rag_core.chat.payloads import masked_pii

    summary = "使用者手機 0912345678"
    req = ChatRequest.model_validate(
        {
            "message": "有什麼管道？",
            "history": [],
            "case_context": {"schema_version": 3, "revision": 1, "summary": summary},
        }
    )
    items = masked_pii(req, True)
    assert items == [{"type": "taiwan_mobile", "field": "summary", "start": 6, "end": 16}]
    assert summary[6:16] == "0912345678"


def test_statement_label_is_not_a_person_name():
    from rag_core.core.anonymizer import anonymize

    text = "[個人陳述]如果我是婦女，我受到了騷擾"
    assert anonymize(text, ner=False).anonymized == text
