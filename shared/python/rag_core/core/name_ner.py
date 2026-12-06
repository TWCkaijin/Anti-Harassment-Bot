"""Optional local NER for person names (second layer next to the regex rules).

Runs the CKIP albert-tiny-chinese-ner ONNX model with onnxruntime on CPU. The model is GPL-3.0
and is not shipped with the repository: set ``NAME_NER_MODEL_DIR`` to a directory holding
``model.onnx`` and ``vocab.txt`` (default: ``admin/frontend/.masking-tiny/<revision>``).
When onnxruntime or the files are missing the module reports itself unavailable and the caller
keeps using the regex rules alone; it never raises into the chat path.
"""

import logging
import os
import re
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

_REVISION = "bcb519856ca93a666b1e48a9daef3f88c9b572a0"
_ROOT = Path(__file__).resolve().parents[4]
_PERSON_IDS = (14, 32, 50, 68)  # B, I, E, S of PERSON
_BEGIN, _END, _SINGLE = 0, 2, 3
_WINDOW, _OVERLAP = 254, 32

_FUNCTION_CHARS = set(
    "說的是有在了也都就還又和跟對把被給叫會要不很好那這我你他她它們請想去來到從但而或與及並"
)


class NameNerUnavailable(RuntimeError):
    """Raised instead of silently skipping NER when ``NAME_NER_REQUIRED`` is on."""


def is_required() -> bool:
    return os.environ.get("NAME_NER_REQUIRED", "").strip().lower() in {"1", "true", "yes", "on"}


_lock = threading.Lock()
_state: dict[str, object] = {"loaded": False, "session": None, "vocab": None}


def _model_dir() -> Path:
    configured = os.environ.get("NAME_NER_MODEL_DIR", "").strip()
    return Path(configured) if configured else _ROOT / "admin/frontend/.masking-tiny" / _REVISION


def _load() -> bool:
    with _lock:
        if _state["loaded"]:
            return _state["session"] is not None
        _state["loaded"] = True
        directory = _model_dir()
        model, vocab_file = directory / "model.onnx", directory / "vocab.txt"
        if not (model.is_file() and vocab_file.is_file()):
            logger.info("Name NER disabled: model files not found in %s", directory)
            return False
        try:
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            _state["session"] = ort.InferenceSession(
                str(model), options, providers=["CPUExecutionProvider"]
            )
            _state["vocab"] = {
                token: index
                for index, token in enumerate(
                    vocab_file.read_text("utf-8").rstrip("\n").split("\n")
                )
            }
        except Exception as exc:  # noqa: BLE001 - optional layer must not break chat
            logger.warning("Name NER disabled: %s", exc)
            _state["session"] = None
            return False
        return True


def is_available() -> bool:
    return _load()


def check_startup() -> None:
    """Refuse to start a service that must mask names with NER but cannot load it."""
    if is_required() and not _load():
        raise NameNerUnavailable(
            "NAME_NER_REQUIRED is set but the NER model or onnxruntime is unavailable "
            f"(model dir: {_model_dir()})"
        )


def _raw_spans(text: str) -> list[tuple[int, int]]:
    import numpy as np

    session, vocab = _state["session"], _state["vocab"]
    unk, cls, sep = vocab["[UNK]"], vocab["[CLS]"], vocab["[SEP]"]
    tokens = [(vocab.get(ch, unk), i) for i, ch in enumerate(text) if not ch.isspace()]
    spans: list[tuple[int, int]] = []
    step = _WINDOW - _OVERLAP
    for offset in range(0, max(len(tokens), 1), step):
        window = tokens[offset : offset + _WINDOW]
        if not window:
            break
        ids = np.array([[cls, *(t[0] for t in window), sep]], dtype=np.int64)
        logits = session.run(
            None,
            {
                "input_ids": ids,
                "attention_mask": np.ones_like(ids),
                "token_type_ids": np.zeros_like(ids),
            },
        )[0][0][1:-1]
        current: list[int] | None = None
        for (_, pos), label in zip(window, logits.argmax(-1), strict=True):
            kind = _PERSON_IDS.index(label) if label in _PERSON_IDS else -1
            if kind < 0:
                if current:
                    spans.append((current[0], current[1]))
                current = None
                continue
            if kind in (_BEGIN, _SINGLE) or current is None or current[1] != pos:
                if current:
                    spans.append((current[0], current[1]))
                current = [pos, pos + 1]
            else:
                current[1] = pos + 1
            if kind in (_END, _SINGLE):
                spans.append((current[0], current[1]))
                current = None
        if current:
            spans.append((current[0], current[1]))
        if offset + _WINDOW >= len(tokens):
            break
    return spans


def _repair(text: str, start: int, end: int, is_surname, is_word) -> tuple[int, int] | None:
    """Fix the model's habit of truncating names: 沈 -> 沈知夏, 映禾 -> 陳映禾."""
    chunk = text[start:end]
    if not re.fullmatch(r"[一-鿿]+", chunk) or len(chunk) > 4:
        return None  # Latin / numeric / over-long spans are not trusted as Chinese names
    if is_surname(chunk[0]) and len(chunk) < 3:
        want = 3 - len(chunk)
        tail = text[end : end + want]
        if (
            len(tail) == want
            and re.fullmatch(r"[一-鿿]+", tail)
            and not (set(tail) & _FUNCTION_CHARS)
        ):
            end += want
    elif len(chunk) == 2 and start > 0 and is_surname(text[start - 1]):
        start -= 1
    if end - start < 2:
        return None  # a lone character such as 李 is far more often vocabulary than a name
    if is_word(text[start:end]):
        return None
    return start, end


def find_names(text: str, is_surname, is_word) -> list[tuple[int, int]]:
    """Return repaired (start, end) person spans, or [] when the model is unavailable."""
    if not text:
        return []
    if not _load():
        if is_required():
            raise NameNerUnavailable("Name NER is required but the model is not available")
        return []
    try:
        repaired = [_repair(text, s, e, is_surname, is_word) for s, e in _raw_spans(text)]
    except Exception as exc:  # noqa: BLE001
        if is_required():
            raise NameNerUnavailable("Name NER is required but inference failed") from exc
        logger.warning("Name NER failed, using rules only: %s", exc)
        return []
    merged: list[tuple[int, int]] = []
    for span in sorted(filter(None, repaired)):
        if merged and span[0] <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], span[1]))
        else:
            merged.append(span)
    return merged
