"""
測試：PII 匿名化模組
"""

import os
from pathlib import Path

import pytest

from rag_core.core.anonymizer import anonymize, mask_spans


def test_anonymize_mobile_phone():
    result = anonymize("我的電話是 0912-345-678")
    assert "[手機號碼]" in result.anonymized
    assert result.was_modified
    assert "taiwan_mobile" in result.detected_types


def test_anonymize_email():
    result = anonymize("聯絡我：victim@example.com")
    assert "[電子郵件]" in result.anonymized
    assert "email" in result.detected_types


def test_anonymize_taiwan_id():
    result = anonymize("我的身份證是 A123456789")
    assert "[身份證號]" in result.anonymized
    assert "taiwan_id" in result.detected_types


def test_no_pii_unchanged():
    text = "我想了解性騷擾防治法的申訴流程"
    result = anonymize(text)
    assert result.anonymized == text
    assert not result.was_modified
    assert result.detected_types == []


@pytest.mark.parametrize(
    "text",
    [
        "事件日期：20260930-20261001；我現在不安全。",
        "事發日期為20240229 20240301。",
        "請參考 1.2.3.4 小節。",
        "章節：1.2.3.4，記錄處理程序。",
        "版本 1.2.3.4 的文件。",
        "女主管遭男部屬試圖環抱，尚未發生接觸。",
        "我剛剛在公車上被人摸屁股了，我該怎麼辦？",
        "性別平等工作法第12條、性騷擾防治法第25條，事件在2026-10-01。",
        "2026/10/01、2026年10月1日、民國115年10月1日；對方正在跟蹤我。",
    ],
)
def test_preserves_legal_context_dates_and_document_numbers(text):
    result = anonymize(text)
    assert result.anonymized == text
    assert result.detected_types == []


@pytest.mark.parametrize(
    "text,identifier,kind,placeholder",
    [
        ("我的手機0912345678請勿外傳", "0912345678", "taiwan_mobile", "[手機號碼]"),
        ("電話(02)1234-5678請勿公開", "(02)1234-5678", "taiwan_phone", "[電話號碼]"),
        ("家裡電話02-2345-6789請勿公開", "02-2345-6789", "taiwan_phone", "[電話號碼]"),
        ("電話是026657896，請勿公開", "026657896", "taiwan_phone", "[電話號碼]"),
        ("住家 07 345 6789 晚上打", "07 345 6789", "taiwan_phone", "[電話號碼]"),
        ("請寄信victim@example.com給我", "victim@example.com", "email", "[電子郵件]"),
        ("我的身分證A123456789請保密", "A123456789", "taiwan_id", "[身份證號]"),
        ("卡號4111111111111111請保密", "4111111111111111", "credit_card", "[信用卡號]"),
        ("IP位址192.0.2.1請保密", "192.0.2.1", "ipv4", "[IP位址]"),
        ("小節記載 IP：1.2.3.4。", "1.2.3.4", "ipv4", "[IP位址]"),
        ("信用卡：20260930-20261001", "20260930-20261001", "credit_card", "[信用卡號]"),
        ("識別碼：20260230-20260301", "20260230-20260301", "credit_card", "[信用卡號]"),
    ],
)
def test_masks_identifiers_next_to_chinese_and_keeps_explicit_pii_context(
    text, identifier, kind, placeholder
):
    result = anonymize(text)
    assert identifier not in result.anonymized
    assert placeholder in result.anonymized
    assert kind in result.detected_types


def test_removing_identifiers_preserves_case_roles_actions_place_time_and_safety():
    text = (
        "我是女主管，對方是男部屬；2026-10-01在公車被摸屁股，我現在不安全。"
        "聯絡電話0912345678；信箱test@example.com。"
    )
    result = anonymize(text)
    for fact in ("女主管", "男部屬", "2026-10-01", "公車", "被摸屁股", "不安全"):
        assert fact in result.anonymized
    assert set(result.detected_types) == {"taiwan_mobile", "email"}
    assert anonymize(result.anonymized).anonymized == result.anonymized


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("我是賴清德，我想了解性騷擾防治", "我是[姓名]，我想了解性騷擾防治"),
        ("我叫王小明，電話0912345678", "我叫[姓名]，電話[手機號碼]"),
        ("主管陳大文一直傳訊息給我", "主管[姓名]一直傳訊息給我"),
        ("同事林美玲說我很漂亮", "同事[姓名]說我很漂亮"),
        ("陳大文經理摸我的肩膀", "[姓名]經理摸我的肩膀"),
        ("他叫王大明，在辦公室", "他叫[姓名]，在辦公室"),
    ],
)
def test_names_are_masked_when_the_context_says_they_are_names(text, masked):
    result = anonymize(text)
    assert result.anonymized == masked
    assert "person_name" in result.detected_types


@pytest.mark.parametrize(
    "text",
    [
        "我是高中生，想問問題",
        "我是林口人。",
        "老師高興地說",
        "我是王老師的學生",
        "我是學生，被老師騷擾",
        "高中老師摸我的肩膀",
        "我想了解性騷擾防治法的申訴流程",
    ],
)
def test_ordinary_words_that_start_with_a_surname_are_not_names(text):
    assert anonymize(text).anonymized == text


def _reset_ner(monkeypatch, **env):
    from rag_core.core import name_ner

    for key in ("NAME_NER_ENABLED", "NAME_NER_MODEL_DIR"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setitem(name_ner._state, "loaded", False)
    monkeypatch.setitem(name_ner._state, "model", None)
    return name_ner


def test_english_names_after_context_are_masked():
    assert "Jason" not in anonymize("我是Jason，在外商公司上班").anonymized
    assert "David" not in anonymize("我的主管 David 常常摸我").anonymized


def test_ner_is_off_unless_enabled(monkeypatch):
    name_ner = _reset_ner(monkeypatch)
    assert not name_ner.is_available()
    assert anonymize("沈知夏一直傳訊息給我").anonymized == "沈知夏一直傳訊息給我"


def test_admin_switch_is_authoritative_and_a_missing_model_falls_back_to_rules(monkeypatch):
    _reset_ner(monkeypatch, NAME_NER_MODEL_DIR="/nonexistent/name-ner")
    text = "沈知夏一直傳訊息給我"
    assert anonymize(text, ner=False).anonymized == text
    assert anonymize(text, ner=True).anonymized == text  # no weights: rules only, no error


def test_checkpoint_reader_refuses_unexpected_globals():
    import io
    import pickle

    from rag_core.core.name_ner import _Weights

    payload = pickle.dumps(__import__("os").getcwd)
    with pytest.raises(pickle.UnpicklingError):
        _Weights(io.BytesIO(payload)).load()


@pytest.fixture
def ner_model(monkeypatch):
    directory = os.environ.get("NAME_NER_TEST_MODEL_DIR")
    if not directory:
        pytest.skip("set NAME_NER_TEST_MODEL_DIR to a directory with the CKIP weights")
    name_ner = _reset_ner(monkeypatch, NAME_NER_ENABLED="1", NAME_NER_MODEL_DIR=directory)
    assert name_ner.is_available()
    return name_ner


class TestLocalNer:
    def test_masks_names_without_context(self, ner_model):
        assert "沈知夏" not in anonymize("沈知夏一直傳訊息給我，我很害怕").anonymized

    def test_repairs_truncated_names_and_remembers_given_name(self, ner_model):
        out = anonymize("我是沈知夏。昨天知夏被叫去辦公室，沈知夏很緊張。").anonymized
        assert "知夏" not in out and "沈" not in out

    def test_common_words_survive(self, ner_model):
        text = "他說我很高興，高中生活很愉快，寶貝"
        assert anonymize(text).anonymized == text

    def test_the_admin_switch_decides_whether_ner_runs(self, ner_model):
        text = "沈知夏一直傳訊息給我"
        assert "沈知夏" not in anonymize(text, ner=True).anonymized
        assert anonymize(text, ner=False).anonymized == text

    def test_mask_spans_reports_ner_names(self, ner_model):
        assert any(n == "person_name" for n, _, _ in mask_spans("陳映禾昨天傳了訊息"))


def test_runtime_config_carries_the_ner_switch():
    from rag_core.core import runtime_config as module

    assert module._build_config({}, source="defaults").enable_name_ner is False
    configured = module._build_config({"enable_name_ner": True}, source="firestore")
    assert configured.enable_name_ner is True
    assert (
        module.resolve_runtime_config(configured, {"enable_name_ner": False}).enable_name_ner
        is False
    )
    with pytest.raises(ValueError, match="boolean"):
        module.resolve_runtime_config(configured, {"enable_name_ner": "yes"})


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs os.fork")
def test_a_forked_worker_is_not_blocked_by_a_lock_held_at_fork_time(monkeypatch):
    """Functions Framework forks the worker after import; a held lock must not carry over."""
    import signal
    import threading
    import time

    name_ner = _reset_ner(monkeypatch, NAME_NER_MODEL_DIR="/nonexistent/name-ner")
    holding = threading.Event()
    release = threading.Event()

    def hold():
        with name_ner._lock:
            holding.set()
            release.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    holding.wait(5)
    pid = os.fork()
    if pid == 0:  # child: would block forever on the inherited lock without the fork hook
        signal.alarm(5)
        name_ner._load()
        os._exit(0)
    deadline = time.monotonic() + 8
    status = None
    while time.monotonic() < deadline:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            break
        time.sleep(0.05)
    release.set()
    thread.join()
    assert status is not None and os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0


class _FakeBucket:
    """Holds objects by name, like the model bucket, and records what was read."""

    def __init__(self, objects):
        self.objects, self.read = objects, []

    def blob(self, name):
        bucket = self

        class Blob:
            def download_to_filename(self, filename, timeout=None):
                bucket.read.append(name)
                Path(filename).write_bytes(bucket.objects[name])

        return Blob()


def _pinned(monkeypatch, name_ner, contents):
    import hashlib

    files = {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}
    monkeypatch.setattr(name_ner, "_FILES", files)
    return files


def test_weights_come_from_the_project_model_bucket(monkeypatch, tmp_path):
    from rag_core.core import name_ner

    contents = {"pytorch_model.bin": b"w", "config.json": b"{}", "vocab.txt": b"[PAD]"}
    _pinned(monkeypatch, name_ner, contents)
    prefix = f"name-ner/{name_ner.REVISION}/"
    bucket = _FakeBucket({prefix + name: data for name, data in contents.items()})
    monkeypatch.setattr(name_ner, "_bucket", lambda: bucket)
    name_ner._download(tmp_path)
    assert sorted(bucket.read) == sorted(prefix + name for name in contents)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == contents
    # A second instance start with an intact cache reads nothing.
    name_ner._download(tmp_path)
    assert len(bucket.read) == len(contents)


def test_a_bucket_copy_that_fails_its_checksum_is_refused(monkeypatch, tmp_path):
    from rag_core.core import name_ner

    _pinned(monkeypatch, name_ner, {"pytorch_model.bin": b"expected"})
    prefix = f"name-ner/{name_ner.REVISION}/"
    monkeypatch.setattr(
        name_ner, "_bucket", lambda: _FakeBucket({prefix + "pytorch_model.bin": b"tampered"})
    )
    with pytest.raises(name_ner.NameNerUnavailable, match="SHA-256"):
        name_ner._download(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_model_bucket_defaults_to_the_project_and_can_be_overridden(monkeypatch):
    from rag_core.core import name_ner
    from rag_core.core.project import project_id

    monkeypatch.delenv("NAME_NER_BUCKET", raising=False)
    assert name_ner._bucket_name() == f"{project_id()}-models"
    monkeypatch.setenv("NAME_NER_BUCKET", "other-models")
    assert name_ner._bucket_name() == "other-models"
