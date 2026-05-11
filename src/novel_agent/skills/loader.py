"""Skill loader — scans ``skills/`` directory and loads/validates YAML skill files.

Each skill file is a YAML document with this schema:

.. code-block:: yaml

    name: quick-paced           # unique skill name (also filename stem)
    type: style                 # style | structure | trope | world | character
    description: "..."          # short description
    version: 1.0.0              # optional
    prompt: "..."               # main text injected into system prompt
    rules:                      # list of specific writing rules
      - "rule 1"
      - "rule 2"
    examples:                   # optional example passages
      - title: "..."
        content: "..."
    # type-specific fields can also be present (e.g. beats, hook_types, world_elements)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


class SkillType(str, Enum):
    STYLE = "style"
    STRUCTURE = "structure"
    TROPE = "trope"
    WORLD = "world"
    CHARACTER = "character"

    @classmethod
    def _missing_(cls, value: str) -> Optional["SkillType"]:
        """Case-insensitive matching."""
        for member in cls:
            if member.value.lower() == value.lower():
                return member
        return None


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class SkillExample:
    """An example passage for a skill."""

    title: str = ""
    content: str = ""


@dataclass
class SkillFile:
    """Represents a single loaded skill YAML file."""

    name: str
    type: SkillType
    description: str = ""
    version: str = "1.0.0"
    prompt: str = ""
    rules: List[str] = field(default_factory=list)
    examples: List[SkillExample] = field(default_factory=list)
    compatible_with: List[str] = field(default_factory=list)
    raw_data: Dict[str, Any] = field(default_factory=dict)

    file_path: str = ""


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class SkillValidationError(Exception):
    """Raised when a skill YAML file fails validation."""

    pass


def _validate_skill(data: dict, path: str) -> None:
    """Validate required fields of a skill YAML."""
    errors: List[str] = []

    if "name" not in data or not data["name"]:
        errors.append("missing 'name' field")
    if "type" not in data:
        errors.append("missing 'type' field")
    else:
        try:
            SkillType(data["type"])
        except ValueError:
            errors.append(
                f"invalid type '{data['type']}'; must be one of: "
                f"{', '.join(t.value for t in SkillType)}"
            )

    if errors:
        raise SkillValidationError(
            f"Skill file '{path}' validation failed: {'; '.join(errors)}"
        )


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


class SkillLoader:
    """Scans a directory for YAML skill files and loads them.

    Args:
        skills_dir: Path to the ``skills/`` directory (absolute or relative).
    """

    def __init__(self, skills_dir: str = "skills"):
        self.skills_dir = Path(skills_dir)
        self._cache: Optional[Dict[str, SkillFile]] = None

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------

    def list_available(self) -> Dict[str, str]:
        """Return a mapping of ``skill_name -> description`` for all available skills."""
        skills = self.load_all()
        return {name: s.description for name, s in skills.items()}

    def find_files(self) -> List[Path]:
        """Find all ``.yaml`` / ``.yml`` files under the skills directory."""
        if not self.skills_dir.is_dir():
            return []
        return sorted(self.skills_dir.rglob("*.yaml")) + sorted(
            self.skills_dir.rglob("*.yml")
        )

    def load_all(self, force_reload: bool = False) -> Dict[str, SkillFile]:
        """Load all skill files, indexed by name.

        Results are cached. Pass ``force_reload=True`` to re-scan.
        """
        if self._cache is not None and not force_reload:
            return self._cache

        skills: Dict[str, SkillFile] = {}
        for filepath in self.find_files():
            try:
                skill = self._load_file(filepath)
                skills[skill.name] = skill
            except (yaml.YAMLError, SkillValidationError) as exc:
                # Log but don't crash — bad files shouldn't break the system
                continue

        self._cache = skills
        return skills

    def load_by_name(self, name: str) -> Optional[SkillFile]:
        """Load a specific skill by name (searches cache then filesystem)."""
        skills = self.load_all()
        if name in skills:
            return skills[name]

        # If not in cache, try direct file lookup
        for filepath in self.find_files():
            if filepath.stem == name:
                return self._load_file(filepath)

        return None

    def load_by_names(self, names: List[str]) -> List[SkillFile]:
        """Load multiple skills by name. Silently skips missing skills."""
        result: List[SkillFile] = []
        for name in names:
            skill = self.load_by_name(name)
            if skill is not None:
                result.append(skill)
        return result

    def load_by_type(self, skill_type: SkillType) -> List[SkillFile]:
        """Load all skills of a given type."""
        skills = self.load_all()
        return [s for s in skills.values() if s.type == skill_type]

    # ------------------------------------------------------------------
    # File loading
    # ------------------------------------------------------------------

    def _load_file(self, filepath: Path) -> SkillFile:
        """Load and validate a single skill YAML file."""
        raw = yaml.safe_load(filepath.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise SkillValidationError(
                f"Skill file '{filepath}' is not a valid YAML mapping"
            )

        _validate_skill(raw, str(filepath))

        examples_raw = raw.get("examples", [])
        examples = []
        if isinstance(examples_raw, list):
            for ex in examples_raw:
                if isinstance(ex, dict):
                    examples.append(
                        SkillExample(
                            title=ex.get("title", ""),
                            content=ex.get("content", ""),
                        )
                    )

        return SkillFile(
            name=raw["name"],
            type=SkillType(raw["type"]),
            description=raw.get("description", ""),
            version=str(raw.get("version", "1.0.0")),
            prompt=raw.get("prompt", ""),
            rules=raw.get("rules", []),
            examples=examples,
            compatible_with=raw.get("compatible_with", []),
            raw_data=raw,
            file_path=str(filepath.resolve()),
        )

    # ------------------------------------------------------------------
    # Config-driven loading
    # ------------------------------------------------------------------

    def load_from_config(self, skill_names: List[str]) -> List[SkillFile]:
        """Load skills referenced in a novel config.

        Handles:
        - Direct skill names: ``quick-paced``
        - Category + name: ``styles/quick-paced``
        - Unknown names: silently skipped

        Args:
            skill_names: List of skill names from the config.

        Returns:
            List of loaded SkillFile objects.
        """
        all_skills = self.load_all()

        result: List[SkillFile] = []
        for name in skill_names:
            # Normalize: handle "styles/quick-paced" -> "quick-paced"
            stem = Path(name).stem
            if stem in all_skills:
                result.append(all_skills[stem])
            else:
                # Try direct filesystem lookup
                skill = self.load_by_name(stem)
                if skill is not None:
                    result.append(skill)
        return result

    def clear_cache(self) -> None:
        """Clear the internal skill cache."""
        self._cache = None
