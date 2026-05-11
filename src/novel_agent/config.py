"""Configuration loader for fanqie-novel-agent.

Reads the project config.yaml, substitutes environment variables
like ${DEEPSEEK_API_KEY}, and returns typed dataclass objects.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import yaml


# ---------------------------------------------------------------------------
# Dataclass models (mirroring config.yaml structure)
# ---------------------------------------------------------------------------


@dataclass
class PowerSystemConfig:
    """力量体系 / Power system configuration."""

    name: str = ""
    levels: List[str] = field(default_factory=list)
    max_level: int = 0


@dataclass
class WorldConfig:
    """世界观设定 / World-building configuration."""

    name: str = ""
    background: str = ""
    power_system: PowerSystemConfig = field(default_factory=PowerSystemConfig)


@dataclass
class ProtagonistConfig:
    """主角设定 / Protagonist configuration."""

    name: str = ""
    starting_power: str = ""
    starter_skill: str = ""
    personality: str = ""
    background: str = ""


@dataclass
class SystemConfig:
    """系统设定 (仅系统流/游戏流需要) / System configuration (optional)."""

    name: str = ""
    stat_types: List[str] = field(default_factory=list)
    rarity_levels: List[str] = field(default_factory=list)


@dataclass
class GenerationConfig:
    """生成设定 / Generation configuration."""

    target_chapters: int = 0
    chapter_word_count: int = 0
    language: str = "zh-CN"
    style: str = ""
    plot_speed: str = ""
    skills: List[str] = field(default_factory=list)  # writing skill names to apply


@dataclass
class NovelConfig:
    """小说基本信息 / Novel top-level configuration."""

    title: str = ""
    author: str = ""
    genre: str = ""
    sub_genre: str = ""
    description: str = ""
    world: WorldConfig = field(default_factory=WorldConfig)
    protagonist: ProtagonistConfig = field(default_factory=ProtagonistConfig)
    system: Optional[SystemConfig] = None
    generation: GenerationConfig = field(default_factory=GenerationConfig)


@dataclass
class FanqieConfig:
    """番茄小说平台配置 / Fanqie platform config."""

    login_url: str = ""


@dataclass
class PublishConfig:
    """发布配置 / Publishing configuration."""

    platform: str = ""
    fanqie: FanqieConfig = field(default_factory=FanqieConfig)


@dataclass
class LLMConfig:
    """LLM 配置 / LLM configuration."""

    provider: str = ""
    model: str = ""
    api_key: str = ""
    temperature: float = 0.8
    max_tokens: int = 4096


@dataclass
class AppConfig:
    """顶层配置 / Top-level application configuration.

    Wraps all sub-configs loaded from config.yaml.
    """

    novel: NovelConfig = field(default_factory=NovelConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    publish: PublishConfig = field(default_factory=PublishConfig)


# ---------------------------------------------------------------------------
# Environment variable substitution
# ---------------------------------------------------------------------------

_env_var_pattern = re.compile(r"\$\{([^}]+)\}")


def resolve_env_vars(value: Any) -> Any:
    """Recursively replace ``${VAR_NAME}`` tokens with ``os.environ`` values.

    Leaves the token unchanged if the environment variable is not set.
    Handles strings, lists, dicts, and nested combinations.
    """
    if isinstance(value, str):
        def _replacer(m: re.Match) -> str:
            var_name = m.group(1)
            return os.environ.get(var_name, m.group(0))
        return _env_var_pattern.sub(_replacer, value)

    if isinstance(value, list):
        return [resolve_env_vars(item) for item in value]

    if isinstance(value, dict):
        return {key: resolve_env_vars(val) for key, val in value.items()}

    return value


# ---------------------------------------------------------------------------
# Factory helpers (convert raw dicts to dataclasses)
# ---------------------------------------------------------------------------


def _build_power_system(d: dict) -> PowerSystemConfig:
    return PowerSystemConfig(
        name=d.get("name", ""),
        levels=d.get("levels", []),
        max_level=d.get("max_level", 0),
    )


def _build_world(d: dict) -> WorldConfig:
    raw = d.get("world", {})
    ps_raw = raw.get("power_system", {})
    return WorldConfig(
        name=raw.get("name", ""),
        background=raw.get("background", ""),
        power_system=_build_power_system(ps_raw),
    )


def _build_protagonist(d: dict) -> ProtagonistConfig:
    raw = d.get("protagonist", {})
    return ProtagonistConfig(
        name=raw.get("name", ""),
        starting_power=raw.get("starting_power", ""),
        starter_skill=raw.get("starter_skill", ""),
        personality=raw.get("personality", ""),
        background=raw.get("background", ""),
    )


def _build_system(d: dict) -> Optional[SystemConfig]:
    raw = d.get("system")
    if raw is None:
        return None
    return SystemConfig(
        name=raw.get("name", ""),
        stat_types=raw.get("stat_types", []),
        rarity_levels=raw.get("rarity_levels", []),
    )


def _build_generation(d: dict) -> GenerationConfig:
    raw = d.get("generation", {})
    return GenerationConfig(
        target_chapters=raw.get("target_chapters", 0),
        chapter_word_count=raw.get("chapter_word_count", 0),
        language=raw.get("language", "zh-CN"),
        style=raw.get("style", ""),
        plot_speed=raw.get("plot_speed", ""),
        skills=raw.get("skills", []),
    )


def _build_novel(d: dict) -> NovelConfig:
    raw = d.get("novel", {})
    return NovelConfig(
        title=raw.get("title", ""),
        author=raw.get("author", ""),
        genre=raw.get("genre", ""),
        sub_genre=raw.get("sub_genre", ""),
        description=raw.get("description", ""),
        world=_build_world(raw),
        protagonist=_build_protagonist(raw),
        system=_build_system(raw),
        generation=_build_generation(raw),
    )


def _build_fanqie(d: dict) -> FanqieConfig:
    return FanqieConfig(
        login_url=d.get("login_url", ""),
    )


def _build_publish(d: dict) -> PublishConfig:
    raw = d.get("publish", {})
    fanqie_raw = raw.get("fanqie", {})
    return PublishConfig(
        platform=raw.get("platform", ""),
        fanqie=_build_fanqie(fanqie_raw),
    )


def _build_llm(d: dict) -> LLMConfig:
    raw = d.get("llm", {})
    return LLMConfig(
        provider=raw.get("provider", ""),
        model=raw.get("model", ""),
        api_key=raw.get("api_key", ""),
        temperature=raw.get("temperature", 0.8),
        max_tokens=raw.get("max_tokens", 4096),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_config(path: str = "config.yaml") -> AppConfig:
    """Load, parse, and validate the YAML configuration file.

    Args:
        path: Path to the YAML configuration file (default: ``config.yaml``).

    Returns:
        An :class:`AppConfig` instance with all resolved values.

    Raises:
        FileNotFoundError: If the YAML file does not exist.
        yaml.YAMLError: If the YAML content is malformed.
    """
    with open(path, "r", encoding="utf-8") as fh:
        raw: Dict[str, Any] = yaml.safe_load(fh)

    # Substitute environment variables in-place across the entire dict
    resolved: Dict[str, Any] = resolve_env_vars(raw)

    return AppConfig(
        novel=_build_novel(resolved),
        llm=_build_llm(resolved),
        publish=_build_publish(resolved),
    )
