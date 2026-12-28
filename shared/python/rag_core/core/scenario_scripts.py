"""Packaged SKILL.md guidance with shared Firestore overrides and generic actions."""

from __future__ import annotations

import json
import math
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import monotonic
from typing import Any

from firebase_admin import firestore
from pydantic import ValidationError

from rag_core.core.chat_response import action_key, action_selector, configured_action_adapter
from rag_core.core.logger import get_logger
from rag_core.core.referral_policy import is_private_referral_action
from rag_core.firestore_clients import get_business_db

logger = get_logger(__name__)

SCENARIO_SCRIPTS_COLLECTION = "scenario_scripts"
SCENARIO_SCRIPTS_CACHE_TTL_SECONDS = 60
_SCRIPT_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_BUILTIN_SKILLS_DIRECTORY = Path(__file__).resolve().parents[1] / "skills"


@dataclass(frozen=True)
class ScenarioAction:
    action: str
    phone_number: str | None = None
    label: str = ""
    url: str | None = None
    id: str | None = None
    title: str | None = None
    options: tuple[dict[str, str], ...] = ()

    def public_dict(self) -> dict[str, Any]:
        fields = {
            "action": self.action,
            "phone_number": self.phone_number,
            "url": self.url,
            "id": self.id,
        }
        public: dict[str, Any] = {**action_selector(fields), "label": self.label}
        if self.action == "options":
            public.update(title=self.title, options=[dict(option) for option in self.options])
        return public


@dataclass(frozen=True)
class ScenarioScript:
    script_id: str
    name: str
    enabled: bool
    priority: int
    trigger_keywords: tuple[str, ...]
    instruction: str
    actions: tuple[ScenarioAction, ...]

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.script_id,
            "name": self.name,
            "enabled": self.enabled,
            "priority": self.priority,
            "trigger_keywords": list(self.trigger_keywords),
            "instruction": self.instruction,
            "actions": [action.public_dict() for action in self.actions],
        }


_cached_scripts: tuple[ScenarioScript, ...] | None = None
_cached_at = 0.0
_snapshot_catalog: ContextVar[tuple[ScenarioScript, ...] | None] = ContextVar(
    "skill_snapshot", default=None
)


@contextmanager
def use_scenario_snapshot(scripts: tuple[ScenarioScript, ...]):
    """Bind immutable Skills to one execution without changing process caches."""
    token = _snapshot_catalog.set(tuple(scripts))
    try:
        yield
    finally:
        _snapshot_catalog.reset(token)


class ScenarioRevisionConflict(ValueError):
    pass


def _revision_ref():
    return get_business_db().collection("admin_versions").document("scenario_scripts")


def get_scenario_revision() -> int:
    return int((_revision_ref().get().to_dict() or {}).get("revision", 0))


def read_scenario_catalog() -> tuple[tuple[ScenarioScript, ...], int]:
    """Pair a catalogue with its revision, rejecting concurrent modifications."""
    for _ in range(3):
        before = get_scenario_revision()
        scripts = list_scenario_scripts(force_refresh=True, strict=True)
        if before == get_scenario_revision():
            return scripts, before
    raise ScenarioRevisionConflict("Skills changed while reading; refresh and retry")


@lru_cache(maxsize=1)
def _builtin_scenario_documents() -> dict[str, dict[str, Any]]:
    """Load JSON-compatible YAML frontmatter and the actual Markdown instructions."""
    documents: dict[str, dict[str, Any]] = {}
    for path in sorted(_BUILTIN_SKILLS_DIRECTORY.glob("*/SKILL.md")):
        try:
            source = path.read_text(encoding="utf-8")
            match = re.fullmatch(r"---\r?\n(.*?)\r?\n---(?:\r?\n|$)(.*)", source, re.DOTALL)
            if not match:
                raise ValueError("SKILL.md requires frontmatter delimiters")
            metadata = json.loads(match.group(1))
            scenario = dict(metadata["metadata"]["scenario"])
            script_id = scenario.pop("id")
            scenario["instruction"] = match.group(2).strip()
            documents[script_id] = validate_scenario_script(script_id, scenario)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.error("Invalid packaged Skill %s: %s", path.name, exc)
    return documents


def _example_scenario_documents() -> dict[str, dict[str, Any]]:
    """Return independent copies so admin seeding never mutates packaged defaults."""
    return json.loads(json.dumps(_builtin_scenario_documents(), ensure_ascii=False))


def _parse_action(value: Any) -> ScenarioAction | None:
    try:
        validated = configured_action_adapter.validate_python(value).model_dump()
    except (ValidationError, TypeError):
        return None
    if "options" in validated:
        validated["options"] = tuple(validated["options"])
    action = ScenarioAction(**validated)
    return None if is_private_referral_action(action) else action


def _parse_script(script_id: str, data: dict[str, Any]) -> ScenarioScript | None:
    if not isinstance(data, dict) or not _SCRIPT_ID_PATTERN.fullmatch(script_id):
        return None
    instruction, keywords = data.get("instruction"), data.get("trigger_keywords")
    if not isinstance(instruction, str) or not isinstance(keywords, list):
        return None
    normalized_instruction = instruction.strip()
    normalized_keywords = tuple(
        keyword.strip().lower()
        for keyword in keywords
        if isinstance(keyword, str) and keyword.strip()
    )
    if not normalized_instruction or not normalized_keywords:
        return None
    raw_actions = data.get("actions", [])
    actions = (
        tuple(action for value in raw_actions if (action := _parse_action(value)))
        if isinstance(raw_actions, list)
        else ()
    )
    priority = data.get("priority", 0)
    name = data.get("name")
    return ScenarioScript(
        script_id=script_id,
        name=name.strip()[:80] if isinstance(name, str) and name.strip() else script_id,
        enabled=data.get("enabled", True) is True,
        priority=(
            priority
            if isinstance(priority, int)
            else int(priority)
            if isinstance(priority, float) and math.isfinite(priority)
            else 0
        ),
        trigger_keywords=normalized_keywords,
        instruction=normalized_instruction[:12000],
        actions=actions,
    )


def _scripts_from_firestore() -> tuple[ScenarioScript, ...]:
    scripts: list[ScenarioScript] = []
    builtins = _builtin_scenario_documents()
    for snapshot in get_business_db().collection(SCENARIO_SCRIPTS_COLLECTION).stream():
        data = snapshot.to_dict()
        if not isinstance(data, dict):
            logger.warning("Ignoring malformed Skill document %s", snapshot.id)
            continue
        # A sparse disabled override must still suppress its packaged counterpart.
        payload = {**builtins.get(snapshot.id, {}), **data}
        script = _parse_script(snapshot.id, payload)
        if script:
            scripts.append(script)
            if not isinstance(payload.get("actions", []), list) or len(script.actions) != len(
                payload.get("actions", [])
            ):
                logger.warning("Ignored invalid action configuration in Skill %s", snapshot.id)
        elif snapshot.id in builtins and data.get("enabled") is False:
            disabled = _parse_script(snapshot.id, {**builtins[snapshot.id], "enabled": False})
            if disabled:
                scripts.append(disabled)
        else:
            logger.warning("Ignoring invalid Skill document %s", snapshot.id)
    return tuple(sorted(scripts, key=lambda script: (-script.priority, script.name)))


def invalidate_scenario_scripts_cache() -> None:
    global _cached_at, _cached_scripts
    _cached_scripts, _cached_at = None, 0.0


def list_scenario_scripts(
    force_refresh: bool = False, *, strict: bool = False
) -> tuple[ScenarioScript, ...]:
    """Return packaged Skills merged by ID with Firestore, including disabled overrides."""
    global _cached_at, _cached_scripts
    snapshot = _snapshot_catalog.get()
    if snapshot is not None:
        return snapshot
    now = monotonic()
    if (
        not force_refresh
        and _cached_scripts is not None
        and now - _cached_at < SCENARIO_SCRIPTS_CACHE_TTL_SECONDS
    ):
        return _cached_scripts
    merged = {
        script_id: script
        for script_id, payload in _builtin_scenario_documents().items()
        if (script := _parse_script(script_id, payload))
    }
    try:
        overrides = _scripts_from_firestore()
        merged.update({script.script_id: script for script in overrides})
    except Exception as exc:
        if strict:
            raise
        logger.warning("Failed to load scenario scripts: %s", exc)
        # Preserve the last loaded overrides, especially disabled Skills, during outages.
        if _cached_scripts is not None:
            merged.update({script.script_id: script for script in _cached_scripts})
    _cached_scripts = tuple(
        sorted(merged.values(), key=lambda script: (-script.priority, script.name))
    )
    _cached_at = now
    return _cached_scripts


def get_scenario_scripts(force_refresh: bool = False) -> tuple[ScenarioScript, ...]:
    return tuple(script for script in list_scenario_scripts(force_refresh) if script.enabled)


def get_matching_scenario_scripts(
    user_message: str,
    history: list[dict[str, Any]] | None = None,
    *,
    catalog: tuple[ScenarioScript, ...] | None = None,
) -> tuple[ScenarioScript, ...]:
    recent_messages = [
        message.get("content", "")
        for message in (history or [])[-2:]
        if isinstance(message, dict) and isinstance(message.get("content"), str)
    ]
    normalized_message = "\n".join([*recent_messages, user_message]).lower()
    return tuple(
        script
        for script in (get_scenario_scripts() if catalog is None else catalog)
        if script.enabled
        if any(keyword in normalized_message for keyword in script.trigger_keywords)
    )


def validate_scenario_script(script_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not _SCRIPT_ID_PATTERN.fullmatch(script_id):
        raise ValueError("Skill ID must use lowercase letters, numbers, _ or -")
    if not isinstance(payload, dict):
        raise ValueError("Skill must be an object")
    if not isinstance(payload.get("actions", []), list):
        raise ValueError("Skill actions must be an array")
    if not isinstance(payload.get("enabled", True), bool):
        raise ValueError("Skill enabled must be a boolean")
    script = _parse_script(script_id, payload)
    if not script:
        raise ValueError("Skill requires a name, instruction and at least one trigger keyword")
    if len(script.actions) != len(payload.get("actions", [])):
        raise ValueError(
            "Skill actions must be valid tel, url or options actions with their required fields"
        )
    keys = [action_key(action.public_dict()) for action in script.actions]
    if len(keys) != len(set(keys)):
        raise ValueError("Skill actions must use distinct selectors")
    return {
        "name": script.name,
        "enabled": script.enabled,
        "priority": script.priority,
        "trigger_keywords": list(script.trigger_keywords),
        "instruction": script.instruction,
        "actions": [action.public_dict() for action in script.actions],
    }


def _write_scenario_catalog(mutation, expected_revision=None):
    db = get_business_db()
    version_ref = _revision_ref()

    @firestore.transactional
    def write(transaction):
        revision = int(
            (version_ref.get(transaction=transaction).to_dict() or {}).get("revision", 0)
        )
        if expected_revision is not None and revision != expected_revision:
            raise ScenarioRevisionConflict("Skills changed; refresh before saving")
        result = mutation(transaction)
        transaction.set(version_ref, {"revision": revision + 1})
        return result

    return write(db.transaction())


def upsert_scenario_script(
    script_id: str,
    payload: dict[str, Any],
    updated_by: str,
    *,
    expected_revision: int | None = None,
) -> ScenarioScript:
    document = validate_scenario_script(script_id, payload)
    document["updated_by"] = updated_by
    document["updated_at"] = firestore.SERVER_TIMESTAMP
    ref = get_business_db().collection(SCENARIO_SCRIPTS_COLLECTION).document(script_id)
    _write_scenario_catalog(lambda transaction: transaction.set(ref, document), expected_revision)
    invalidate_scenario_scripts_cache()
    return _parse_script(script_id, document)


def delete_scenario_script(script_id: str, *, expected_revision: int | None = None) -> None:
    if not _SCRIPT_ID_PATTERN.fullmatch(script_id):
        raise ValueError("Invalid Skill ID")
    reference = get_business_db().collection(SCENARIO_SCRIPTS_COLLECTION).document(script_id)
    builtins = _builtin_scenario_documents()

    def mutate(transaction):
        if script_id in builtins:
            transaction.set(
                reference,
                {**builtins[script_id], "enabled": False, "updated_at": firestore.SERVER_TIMESTAMP},
            )
        else:
            transaction.delete(reference)

    _write_scenario_catalog(mutate, expected_revision)
    invalidate_scenario_scripts_cache()


def seed_example_scenario_scripts(
    updated_by: str = "admin", *, expected_revision: int | None = None
) -> tuple[ScenarioScript, ...]:
    collection = get_business_db().collection(SCENARIO_SCRIPTS_COLLECTION)
    example_documents = _example_scenario_documents()

    def seed(transaction):
        rows = [
            (script_id, payload, collection.document(script_id))
            for script_id, payload in example_documents.items()
        ]
        missing = [
            (script_id, payload, ref)
            for script_id, payload, ref in rows
            if not ref.get(transaction=transaction).exists
        ]
        for script_id, payload, ref in missing:
            document = validate_scenario_script(script_id, payload)
            document["updated_by"] = updated_by
            document["updated_at"] = firestore.SERVER_TIMESTAMP
            transaction.set(ref, document)

    _write_scenario_catalog(seed, expected_revision)
    invalidate_scenario_scripts_cache()
    example_ids = set(example_documents)
    return tuple(
        script
        for script in list_scenario_scripts(True, strict=True)
        if script.script_id in example_ids
    )


# All enabled skills are shown in full while they fit this budget, so the model can
# pick them by meaning. A larger catalog falls back to keyword-matched skills in
# full plus a one-line entry for each of the others.
SKILL_PROMPT_BUDGET_CHARS = 8000
SKILL_SELECTION_HEADER = (
    "# 可用技能\n以下是管理者設定的情境技能。依本輪使用者的實際需求與語意判斷哪些適用，"
    "不要求使用者說出特定關鍵字；不適用的技能直接忽略，不為了使用技能而改變回答方向。"
    "第一階段在 plan.skill_ids 列出本輪實際依循的技能 id（最多4個，沒有就給 []），"
    "只能使用下列 id。action_buttons 只能使用全文列出技能的動作。"
)


def select_skills_for_prompt(
    catalog: tuple[ScenarioScript, ...],
    user_message: str,
    history: list[dict[str, Any]] | None = None,
) -> tuple[tuple[ScenarioScript, ...], tuple[ScenarioScript, ...]]:
    """Return (skills shown in full, skills listed by name only)."""
    enabled = tuple(script for script in catalog if script.enabled)
    if len(format_scenario_instruction(enabled)) <= SKILL_PROMPT_BUDGET_CHARS:
        return enabled, ()
    full = get_matching_scenario_scripts(user_message, history, catalog=enabled)
    return full, tuple(script for script in enabled if script not in full)


def format_skill_prompt(
    full: tuple[ScenarioScript, ...], listed: tuple[ScenarioScript, ...] = ()
) -> str:
    parts = [SKILL_SELECTION_HEADER]
    if full:
        parts.append(
            "\n\n".join(
                f"[id: {script.script_id}]\n{block}"
                for script, block in zip(full, _instruction_blocks(full), strict=True)
            )
        )
    if listed:
        parts.append(
            "## 其他技能（只列名稱；若適用，依共同服務原則回答並列入 skill_ids）\n"
            + "\n".join(
                f"- {script.script_id}：{script.name}｜{script.instruction.splitlines()[0][:100]}"
                for script in listed
            )
        )
    return "\n\n".join(parts)


def format_scenario_instruction(scripts: tuple[ScenarioScript, ...]) -> str:
    return "\n\n".join(_instruction_blocks(scripts))


def _instruction_blocks(scripts: tuple[ScenarioScript, ...]) -> list[str]:
    blocks: list[str] = []
    seen: set[tuple[str, str]] = set()
    for script in scripts:
        unique_actions: list[ScenarioAction] = []
        duplicate_selectors: list[dict[str, str]] = []
        for action in script.actions:
            key = action_key(action.public_dict())
            if key in seen:
                duplicate_selectors.append(action_selector(action.public_dict()))
            else:
                seen.add(key)
                unique_actions.append(action)
        action_lines = "\n".join(
            f"- {action.label}: {json.dumps(action_selector(action.public_dict()), ensure_ascii=False)}"
            + (
                f"；選項問答內容：{json.dumps({'title': action.title, 'options': action.options}, ensure_ascii=False)}"
                if action.action == "options"
                else ""
            )
            for action in unique_actions
        )
        duplicate_note = (
            "\n以下重複 selector 使用前面較高優先序 Skill 已列出的標籤與選項，"
            "不使用本段指示中與其衝突的動作定義："
            + json.dumps(duplicate_selectors, ensure_ascii=False)
            if duplicate_selectors
            else ""
        )
        blocks.append(
            f"## 情境腳本：{script.name}\n{script.instruction}"
            f"\n可用 action_buttons：\n{action_lines or '無新增動作'}{duplicate_note}"
        )
    return blocks


def available_actions(scripts: tuple[ScenarioScript, ...]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for script in scripts:
        for action in script.actions:
            key = action_key(action.public_dict())
            if key not in seen:
                seen.add(key)
                actions.append(action.public_dict())
    return actions
