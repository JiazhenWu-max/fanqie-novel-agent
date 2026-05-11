"""Skill compiler — compiles loaded skills into system prompt text.

The compiler takes one or more :class:`SkillFile` objects and produces
optimized prompt text that gets injected into:

1. **System prompt** — rules, style guidance, structure requirements
2. **Context prompt** — examples, world-building details, beat structures

This keeps the skill system cleanly separated from the generation logic.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Set

from .loader import SkillFile, SkillType


# ---------------------------------------------------------------------------
# Compatibility checking
# ---------------------------------------------------------------------------

# Skills that conflict with each other
_INCOMPATIBLE_PAIRS: Set[tuple] = {
    # Style conflicts
    ("quick-paced", "detailed-description"),
    # Structure conflicts
    ("three-act", "chapter-hook"),
}

# Skills that naturally complement each other
_COMPLEMENTARY_PAIRS: Set[tuple] = {
    ("quick-paced", "face-slapping"),
    ("quick-paced", "level-up"),
    ("detailed-description", "xianxia-cultivation"),
    ("quick-paced", "chapter-hook"),
    ("three-act", "detailed-description"),
}


def _normalize_name(name: str) -> str:
    return name.lower().replace("-", "_").replace(" ", "_")


def _check_compatibility(
    skills: List[SkillFile],
) -> List[str]:
    """Check a list of skills for conflicts.

    Returns:
        List of warning messages (empty if all compatible).
    """
    warnings: List[str] = []
    names = [s.name for s in skills]

    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            pair = tuple(sorted([_normalize_name(a), _normalize_name(b)]))
            if pair in _INCOMPATIBLE_PAIRS:
                warnings.append(
                    f"⚠️  '{a}' and '{b}' may conflict (incompatible styles/structures)"
                )

    return warnings


def _list_complementary(
    skills: List[SkillFile],
) -> List[str]:
    """Suggest complementary skills that could be added."""
    suggestions: List[str] = []
    names = {_normalize_name(s.name) for s in skills}

    # Check if any complementary pair has only one member present
    for pair in _COMPLEMENTARY_PAIRS:
        a, b = pair
        if _normalize_name(a) in names and _normalize_name(b) not in names:
            suggestions.append(b)
        elif _normalize_name(b) in names and _normalize_name(a) not in names:
            suggestions.append(a)

    return suggestions


# ---------------------------------------------------------------------------
# Compiler
# ---------------------------------------------------------------------------


class SkillCompiler:
    """Compiles skills into system/context prompt injections.

    Args:
        all_skills: Full dict of available skills (from SkillLoader) — used
            for compatibility checking and suggestions. Can be empty.
    """

    def __init__(self, all_skills: Optional[Dict[str, SkillFile]] = None):
        self.all_skills = all_skills or {}

    # ------------------------------------------------------------------
    # Main compilation
    # ------------------------------------------------------------------

    def compile_system_prompt_block(
        self, skill_names: List[str]
    ) -> str:
        """Compile selected skills into a system prompt block.

        This is the main method called by the generator. It produces
        structured text that gets appended to the system prompt.

        Args:
            skill_names: List of skill names to compile.

        Returns:
            A formatted string block to inject into the system prompt.
        """
        from .loader import SkillLoader

        # Load the skills
        loader = SkillLoader()
        skills = loader.load_from_config(skill_names)

        if not skills:
            return ""

        parts: list[str] = []
        parts.append("")
        parts.append("=" * 50)
        parts.append("【写作技能配置】")
        parts.append("=" * 50)
        parts.append("")

        # Group by type for organized output
        by_type: Dict[SkillType, List[SkillFile]] = {}
        for skill in skills:
            by_type.setdefault(skill.type, []).append(skill)

        for skill_type in [
            SkillType.STYLE,
            SkillType.STRUCTURE,
            SkillType.TROPE,
            SkillType.WORLD,
            SkillType.CHARACTER,
        ]:
            type_skills = by_type.get(skill_type, [])
            if not type_skills:
                continue

            type_labels = {
                SkillType.STYLE: "📝 写作风格",
                SkillType.STRUCTURE: "📐 章节结构",
                SkillType.TROPE: "⚔️ 套路技巧",
                SkillType.WORLD: "🌍 世界观设定",
                SkillType.CHARACTER: "👤 人物设定",
            }

            for skill in type_skills:
                parts.append(f"【{type_labels.get(skill_type, skill_type.value)}】{skill.name}")
                parts.append(skill.description)
                parts.append("")

                if skill.prompt:
                    parts.append(skill.prompt)
                    parts.append("")

                if skill.rules:
                    parts.append("写作规则：")
                    for i, rule in enumerate(skill.rules, 1):
                        parts.append(f"  {i}. {rule}")
                    parts.append("")

        # Add structure-specific guidance
        for skill in skills:
            if skill.type == SkillType.STRUCTURE:
                structure_data = skill.raw_data
                if "chapter_structure" in structure_data:
                    parts.append("章节结构模板：")
                    cs = structure_data["chapter_structure"]
                    for act_key, act_data in cs.items():
                        if isinstance(act_data, dict):
                            act_name = act_data.get("name", act_key)
                            act_pct = act_data.get("percentage", "?")
                            parts.append(f"  - {act_name} (约占{act_pct}%)")
                            for elem in act_data.get("elements", []):
                                parts.append(f"    · {elem}")
                    parts.append("")

                if "hook_types" in structure_data:
                    parts.append("钩子类型参考：")
                    for ht in structure_data["hook_types"]:
                        if isinstance(ht, dict):
                            parts.append(f"  - {ht.get('name', '')}: {ht.get('example', '')}")
                    parts.append("")

        # Add world-building elements
        for skill in skills:
            if skill.type == SkillType.WORLD:
                world_data = skill.raw_data
                if "world_elements" in world_data:
                    we = world_data["world_elements"]
                    if isinstance(we, dict):
                        for key, val in we.items():
                            if isinstance(val, dict):
                                parts.append(f"  {key}: {val.get('description', '')}")
                                for concept in val.get("key_concepts", []):
                                    parts.append(f"    · {concept}")
                            elif isinstance(val, list):
                                parts.append(f"  {key}:")
                                for item in val:
                                    if isinstance(item, dict):
                                        parts.append(f"    · {item.get('type', '')}: {item.get('description', '')}")
                                    else:
                                        parts.append(f"    · {item}")
                    parts.append("")

        return "\n".join(parts).strip()

    # ------------------------------------------------------------------
    # Example compilation
    # ------------------------------------------------------------------

    def compile_examples_block(self, skill_names: List[str]) -> str:
        """Compile examples from selected skills into a context block.

        Examples are injected into the user message context, not the system
        prompt, to give the LLM concrete reference passages.

        IMPORTANT: the instruction now frames examples as mandatory style
        templates, not optional references.
        """
        from .loader import SkillLoader

        loader = SkillLoader()
        skills = loader.load_from_config(skill_names)

        parts: list[str] = []
        for skill in skills:
            if not skill.examples:
                continue
            parts.append(f"【{skill.name}风格模板——你必须模仿的原文示例】")
            parts.append("下面是你必须严格模仿的原文片段。你的每一句话都要与这个风格保持一致——痞里痞气、短句快节奏、吐槽不断、黑色幽默。")
            parts.append("")
            for ex in skill.examples:
                if ex.content:
                    parts.append("---")
                    parts.append(f"【{ex.title}】")
                    parts.append(ex.content)
                    parts.append("---")
            parts.append("")

        return "\n".join(parts).strip()

    # ------------------------------------------------------------------
    # Tropes/beats compilation
    # ------------------------------------------------------------------

    def compile_trope_guidance(self, skill_names: List[str]) -> str:
        """Compile trope beat structures into a guidance block.

        This gives the LLM a roadmap for executing a trope — e.g.,
        the three phases of "face-slapping" or "level-up".
        """
        from .loader import SkillLoader

        loader = SkillLoader()
        skills = loader.load_from_config(skill_names)

        parts: list[str] = []
        for skill in skills:
            if skill.type != SkillType.TROPE:
                continue
            beats = skill.raw_data.get("beats", [])
            if not beats:
                continue

            parts.append(f"【{skill.name}套路节奏】")
            for beat in beats:
                if isinstance(beat, dict):
                    phase = beat.get("phase", "")
                    elements = beat.get("elements", [])
                    if phase:
                        parts.append(f"  [{phase}]")
                    for elem in elements:
                        parts.append(f"    · {elem}")
            parts.append("")

        return "\n".join(parts).strip()

    # ------------------------------------------------------------------
    # Info
    # ------------------------------------------------------------------

    def get_loaded_skills_info(self, skill_names: List[str]) -> List[dict]:
        """Get info about loaded skills for display (e.g., in status command).

        Returns:
            List of dicts with keys: name, type, description, version, file
        """
        from .loader import SkillLoader

        loader = SkillLoader()
        skills = loader.load_from_config(skill_names)

        return [
            {
                "name": s.name,
                "type": s.type.value,
                "description": s.description,
                "version": s.version,
                "file": s.file_path,
                "rules_count": len(s.rules),
                "examples_count": len(s.examples),
            }
            for s in skills
        ]

    def validate_skills(self, skill_names: List[str]) -> List[str]:
        """Validate skill selections and return warnings/suggestions.

        Returns:
            List of messages (info, warnings, suggestions).
        """
        from .loader import SkillLoader

        loader = SkillLoader()
        skills = loader.load_from_config(skill_names)

        messages: List[str] = []

        if not skills:
            messages.append("⚠️  未找到任何匹配的技能文件")
            return messages

        messages.append(f"✅ 已加载 {len(skills)} 个技能")

        # Compatibility warnings
        warnings = _check_compatibility(skills)
        messages.extend(warnings)

        # Suggestions
        suggestions = _list_complementary(skills)
        if suggestions:
            messages.append(
                f"💡 建议搭配使用: {', '.join(suggestions)}"
            )

        return messages
