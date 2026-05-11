"""Writing Style Skill System — customize writing style, narrative structure, tropes, and world templates.

This package loads YAML skill files from the ``skills/`` directory and compiles
them into system prompt injections for the DeepSeek generator.

Usage::

    from novel_agent.skills.loader import SkillLoader
    from novel_agent.skills.compiler import SkillCompiler

    loader = SkillLoader("skills/")
    skills = loader.load_all()
    compiler = SkillCompiler(skills)
    prompt = compiler.compile(["quick-paced", "three-act", "face-slapping"])
"""

from .loader import SkillLoader, SkillFile, SkillType
from .compiler import SkillCompiler
