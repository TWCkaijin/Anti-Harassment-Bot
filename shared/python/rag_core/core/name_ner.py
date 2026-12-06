"""Optional local NER for person names (second layer next to the regex rules).

Runs the CKIP ``albert-tiny-chinese-ner`` weights with plain numpy, so the service needs no
torch or onnxruntime. The weights are GPL-3.0 and are never stored in this repository: at
startup they are downloaded from the author's Hugging Face repository at a pinned revision,
checked against a SHA-256, and cached under ``NAME_NER_CACHE_DIR`` (default: the system
temporary directory, which is the writable location on Firebase Functions).

Environment:
- ``NAME_NER_ENABLED=1``  download and use the model when possible; otherwise rules only.
- ``NAME_NER_REQUIRED=1`` implies enabled and fails closed: no model means no service.
- ``NAME_NER_MODEL_DIR``  use an existing directory holding ``pytorch_model.bin``,
  ``config.json`` and ``vocab.txt`` instead of downloading (offline or local development).
"""

import hashlib
import json
import logging
import math
import os
import pickle
import re
import tempfile
import threading
import zipfile
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

REVISION = "bcb519856ca93a666b1e48a9daef3f88c9b572a0"
_SOURCE = f"https://huggingface.co/ckiplab/albert-tiny-chinese-ner/resolve/{REVISION}/"
_FILES = {
    "pytorch_model.bin": "03f6e38f92ada4b59b88ae9122a50a0c98b85f07722ff1234048928e55ed10d3",
    "config.json": None,
    "vocab.txt": "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c",
}
_PERSON_IDS = (14, 32, 50, 68)  # B, I, E, S of PERSON
_BEGIN, _END, _SINGLE = 0, 2, 3
_WINDOW, _OVERLAP = 254, 32

_FUNCTION_CHARS = set(
    "說的是有在了也都就還又和跟對把被給叫會要不很好那這我你他她它們請想去來到從但而或與及並"
)

_PREFIX = "albert.encoder.albert_layer_groups.0.albert_layers.0."


class NameNerUnavailable(RuntimeError):
    """Raised instead of silently skipping NER when ``NAME_NER_REQUIRED`` is on."""


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def is_required() -> bool:
    return _flag("NAME_NER_REQUIRED")


def is_enabled() -> bool:
    return is_required() or _flag("NAME_NER_ENABLED")


_lock = threading.Lock()
_state: dict[str, object] = {"loaded": False, "model": None}


# ── weights ──────────────────────────────────────────────────────────────────


class _Weights(pickle.Unpickler):
    """Read a PyTorch checkpoint without torch, refusing every non-tensor global."""

    def find_class(self, module, name):
        if (module, name) == ("collections", "OrderedDict"):
            import collections

            return collections.OrderedDict
        if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
            return lambda storage, offset, size, stride, *_: (storage, offset, tuple(size))
        if module == "torch" and name in {"FloatStorage", "LongStorage"}:
            return name
        raise pickle.UnpicklingError(f"unexpected global {module}.{name} in checkpoint")

    def persistent_load(self, pid):
        return pid[1], pid[2]  # (storage kind, storage key)


def _read_checkpoint(path: Path) -> dict[str, np.ndarray]:
    with zipfile.ZipFile(path) as archive:
        pickle_name = next(n for n in archive.namelist() if n.endswith("/data.pkl"))
        root = pickle_name[: -len("data.pkl")]
        raw = _Weights(archive.open(pickle_name)).load()
        tensors = {}
        for key, ((kind, storage), offset, shape) in raw.items():
            if kind != "FloatStorage":
                continue
            data = np.frombuffer(archive.read(f"{root}data/{storage}"), dtype="<f4")
            count = int(np.prod(shape)) if shape else 1
            tensors[key] = data[offset : offset + count].reshape(shape).copy()
        return tensors


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _intact(path: Path, checksum: str | None) -> bool:
    return path.is_file() and (checksum is None or _sha256(path) == checksum)


def _download(directory: Path) -> None:
    import httpx

    directory.mkdir(parents=True, exist_ok=True)
    for name, checksum in _FILES.items():
        target = directory / name
        if _intact(target, checksum):
            continue
        partial = directory / f".{name}.part"
        with httpx.stream("GET", _SOURCE + name, follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with partial.open("wb") as handle:
                for block in response.iter_bytes():
                    handle.write(block)
        if checksum and _sha256(partial) != checksum:
            partial.unlink(missing_ok=True)
            raise NameNerUnavailable(f"{name} did not match its pinned SHA-256")
        partial.replace(target)


def _model_dir() -> Path:
    configured = os.environ.get("NAME_NER_MODEL_DIR", "").strip()
    if configured:
        return Path(configured)
    cache = os.environ.get("NAME_NER_CACHE_DIR", "").strip() or tempfile.gettempdir()
    return Path(cache) / "name-ner" / REVISION


# ── numpy ALBERT ─────────────────────────────────────────────────────────────


def _layer_norm(x, weight, bias, eps):
    mean = x.mean(-1, keepdims=True)
    var = ((x - mean) ** 2).mean(-1, keepdims=True)
    return (x - mean) / np.sqrt(var + eps) * weight + bias


def _erf(x):
    # Abramowitz & Stegun 7.1.26 (|error| < 1.5e-7), far faster than a per-element math.erf.
    sign = np.sign(x)
    x = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * x)
    poly = t * (
        0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))
    )
    return sign * (1.0 - poly * np.exp(-x * x))


def _gelu(x):
    return 0.5 * x * (1.0 + _erf(x / math.sqrt(2.0)))


class _Albert:
    def __init__(self, weights: dict[str, np.ndarray], config: dict, vocab: dict[str, int]):
        self.w = weights
        self.vocab = vocab
        self.heads = config["num_attention_heads"]
        self.layers = config["num_hidden_layers"]
        self.eps = config["layer_norm_eps"]

    def _linear(self, x, name):
        return x @ self.w[name + ".weight"].T + self.w[name + ".bias"]

    def _norm(self, x, name):
        return _layer_norm(x, self.w[name + ".weight"], self.w[name + ".bias"], self.eps)

    def logits(self, ids: np.ndarray) -> np.ndarray:
        w, steps = self.w, ids.shape[0]
        x = (
            w["albert.embeddings.word_embeddings.weight"][ids]
            + w["albert.embeddings.position_embeddings.weight"][:steps]
            + w["albert.embeddings.token_type_embeddings.weight"][0]
        )
        x = self._norm(x, "albert.embeddings.LayerNorm")
        x = self._linear(x, "albert.encoder.embedding_hidden_mapping_in")
        size = x.shape[-1] // self.heads
        for _ in range(self.layers):
            q, k, v = (
                self._linear(x, _PREFIX + f"attention.{n}").reshape(steps, self.heads, size)
                for n in ("query", "key", "value")
            )
            scores = np.einsum("qhd,khd->hqk", q, k) / np.sqrt(size)
            scores -= scores.max(-1, keepdims=True)
            probs = np.exp(scores)
            probs /= probs.sum(-1, keepdims=True)
            context = np.einsum("hqk,khd->qhd", probs, v).reshape(steps, -1)
            attended = self._norm(
                x + self._linear(context, _PREFIX + "attention.dense"),
                _PREFIX + "attention.LayerNorm",
            )
            hidden = _gelu(self._linear(attended, _PREFIX + "ffn"))
            x = self._norm(
                attended + self._linear(hidden, _PREFIX + "ffn_output"),
                _PREFIX + "full_layer_layer_norm",
            )
        return self._linear(x, "classifier")


def _build() -> _Albert:
    directory = _model_dir()
    if not all(_intact(directory / name, checksum) for name, checksum in _FILES.items()):
        if os.environ.get("NAME_NER_MODEL_DIR", "").strip():
            raise NameNerUnavailable(f"NAME_NER_MODEL_DIR {directory} is missing model files")
        _download(directory)
    weights = _read_checkpoint(directory / "pytorch_model.bin")
    config = json.loads((directory / "config.json").read_text("utf-8"))
    vocab = {
        token: index
        for index, token in enumerate((directory / "vocab.txt").read_text("utf-8").split("\n"))
    }
    return _Albert(weights, config, vocab)


def _load() -> bool:
    with _lock:
        if _state["loaded"]:
            return _state["model"] is not None
        _state["loaded"] = True
        try:
            _state["model"] = _build()
        except Exception as exc:  # noqa: BLE001 - optional layer must not break chat
            logger.warning("Name NER disabled: %s", exc)
            _state["model"] = None
            return False
        return True


def is_available() -> bool:
    return is_enabled() and _load()


def check_startup() -> None:
    """Refuse to start a service that must mask names with NER but cannot load it."""
    if is_required() and not _load():
        raise NameNerUnavailable(
            f"NAME_NER_REQUIRED is set but the NER weights could not be loaded ({_model_dir()})"
        )


# ── decoding ─────────────────────────────────────────────────────────────────


def _raw_spans(text: str) -> list[tuple[int, int]]:
    model: _Albert = _state["model"]  # type: ignore[assignment]
    vocab = model.vocab
    unk, cls, sep = vocab["[UNK]"], vocab["[CLS]"], vocab["[SEP]"]
    tokens = [(vocab.get(ch, unk), i) for i, ch in enumerate(text) if not ch.isspace()]
    spans: list[tuple[int, int]] = []
    step = _WINDOW - _OVERLAP
    for offset in range(0, max(len(tokens), 1), step):
        window = tokens[offset : offset + _WINDOW]
        if not window:
            break
        ids = np.array([cls, *(t[0] for t in window), sep], dtype=np.int64)
        labels = model.logits(ids)[1:-1].argmax(-1)
        current: list[int] | None = None
        for (_, pos), label in zip(window, labels, strict=True):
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


def preload() -> None:
    """Warm the model in the background so the first masked request does not wait for it."""
    threading.Thread(target=_load, name="name-ner-preload", daemon=True).start()


def find_names(text: str, is_surname, is_word, wanted: bool | None = None) -> list[tuple[int, int]]:
    """Return repaired (start, end) person spans, or [] when NER is off or unavailable.

    ``wanted`` is the admin switch; ``None`` falls back to the environment. A required
    deployment (``NAME_NER_REQUIRED``) uses NER whatever the switch says.
    """
    if not text:
        return []
    if not (is_required() or (is_enabled() if wanted is None else wanted)):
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
