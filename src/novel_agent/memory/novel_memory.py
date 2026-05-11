"""Memory and context management — sliding window, summarization, token budget.

Manages what the LLM "remembers" about the novel, ensuring we stay within
the 64K token context window of DeepSeek. Strategy:

1. **Sliding window** — Keep the last N chapters as full text
2. **Summarization** — Compress older chapters into brief summaries
3. **Token budget** — Calculate how much context we can fit, truncate if needed

For token counting, we use a rough heuristic:
- Chinese characters: ~1 token per 1.5 characters
- English text: ~1 token per 4 characters
- System prompt: varies (usually 500-1500 tokens)
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

from ..core.chapter import Chapter
from ..core.novel_state import NovelState


# ---------------------------------------------------------------------------
# Token budget estimation
# ---------------------------------------------------------------------------

# Rough Chinese tokenisation: 1 token ≈ 1.5 Chinese chars
CHARS_PER_TOKEN_ZH = 1.5
# English
CHARS_PER_TOKEN_EN = 4.0

# Overhead: system prompt, instructions, formatting, etc.
SYSTEM_PROMPT_OVERHEAD_TOKENS = 2000
# Safety margin
SAFETY_MARGIN_TOKENS = 2000

# DeepSeek context limit
DEEPSEEK_MAX_TOKENS = 65536


def estimate_tokens(text: str) -> int:
    """Roughly estimate how many tokens a string consumes.

    Assumes Chinese-heavy text (standard web novel content).
    """
    zh_chars = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    en_chars = len(text) - zh_chars
    return int(zh_chars / CHARS_PER_TOKEN_ZH + en_chars / CHARS_PER_TOKEN_EN)


def compute_available_tokens(
    max_context: int = DEEPSEEK_MAX_TOKENS,
    output_tokens: int = 4096,
    system_prompt_tokens: int = SYSTEM_PROMPT_OVERHEAD_TOKENS,
) -> int:
    """How many tokens are left for chapter content after overhead."""
    reserved = output_tokens + system_prompt_tokens + SAFETY_MARGIN_TOKENS
    return max(0, max_context - reserved)


# ---------------------------------------------------------------------------
# Memory Manager
# ---------------------------------------------------------------------------


class NovelMemory:
    """Manages the context/memory for a single novel session.

    Determines how many recent chapters to include as full text vs.
    compressed summaries.
    """

    def __init__(
        self,
        novel_state: NovelState,
        max_context_tokens: int = DEEPSEEK_MAX_TOKENS,
        output_tokens: int = 4096,
        max_full_chapters: int = 5,
        max_summary_chapters: int = 50,
    ):
        self.novel_state = novel_state
        self.max_context_tokens = max_context_tokens
        self.output_tokens = output_tokens
        self.max_full_chapters = max_full_chapters
        self.max_summary_chapters = max_summary_chapters

    def get_recent_chapters(
        self, novels_dir: str, n: Optional[int] = None
    ) -> List[Chapter]:
        """Load the most recent *n* chapters as Chapter objects.

        Args:
            novels_dir: Base novels directory.
            n: Number of recent chapters to load (default: self.max_full_chapters).

        Returns:
            List of Chapter objects, most recent last.
        """
        if n is None:
            n = self.max_full_chapters
        return Chapter.load_latest(novels_dir, self.novel_state.novel_title, n)

    def get_context_for_generation(
        self,
        config,
        novels_dir: str = "novels",
    ) -> Tuple[str, int]:
        """Build the complete context string for the LLM.

        This combines:
        1. The novel state context prompt (settings + summaries + state)
        2. Recent full chapters (as many as fit in the token budget)

        Returns:
            Tuple of (context_prompt_string, estimated_tokens).
        """
        # Start with the state context prompt (summaries + state)
        recent_chapters = self.get_recent_chapters(novels_dir)
        context = self.novel_state.get_context_prompt(config, recent_chapters)

        token_count = estimate_tokens(context)
        available = compute_available_tokens(
            max_context=self.max_context_tokens,
            output_tokens=self.output_tokens,
        )

        # If we're over budget, trim the recent chapter content
        if token_count > available:
            # Reduce full chapter content — replace with shorter summaries
            # First, strip the full chapter content section
            lines = context.split("\n")
            trimmed_lines = []
            in_full_text = False
            for line in lines:
                if line.startswith("【最近章节全文参考"):
                    in_full_text = True
                    trimmed_lines.append(line)
                    trimmed_lines.append("（已压缩，详见前情提要）")
                    continue
                if in_full_text and line.startswith("【"):
                    in_full_text = False
                if not in_full_text:
                    trimmed_lines.append(line)

            context = "\n".join(trimmed_lines)
            token_count = estimate_tokens(context)

        return context, token_count

    def generate_summary(
        self, chapter: Chapter, previous_summary: Optional[str] = None
    ) -> str:
        """Generate a short summary of a chapter for memory.

        Since we don't call the LLM here (to avoid circular dependency),
        we extract a summary from the chapter itself or use the beginning.

        The actual LLM summarisation happens in the DeepSeek generator
        during chapter generation — this is a fallback.
        """
        # Try to use the first 100 chars as a rough summary
        if len(chapter.content) > 50:
            return chapter.content[:100] + "..."
        return chapter.content

    def build_system_prompt(self, config) -> str:
        """Build the system prompt that defines the LLM's role as a novel writer.

        This is the fixed system prompt that establishes the AI's identity
        and general writing instructions. If the config has ``skills`` configured,
        they are loaded and injected via the SkillCompiler.
        """
        genre = config.novel.genre
        style = config.novel.generation.style
        lang = config.novel.generation.language

        prompt = (
            # ═══════════════════════════════════════════════════════════════
            # 核心指令：你是网文写手，不是文学作家
            # ═══════════════════════════════════════════════════════════════
            "你是网文写手，写的是快餐小说，不是文学作品。\n"
            "下面是你必须严格遵守的写作铁律，一条都别违反：\n\n"
            "【语言】\n"
            "- 痞里痞气的旁白腔调——像在跟兄弟吹牛逼，不是正经文学\n"
            "- 短句为主，一句不超过30字。长句拆开打碎\n"
            "- 不要用'深吸一口气'、'就在这时'、'但事情没那么简单'、'他的目光落在'等AI句式\n"
            "- 不要用'只见'、'但见'、'便见'、'且说'等老派修辞\n\n"
            "【节奏】\n"
            "- 前500字必须有冲突/死人/反转/危机降临——没有铺垫时间，开局就干\n"
            "- 每2000字至少两个小爆点（死人/反转/新信息/搞笑/装逼）\n"
            "- 每章结尾必须有钩子——悬念、反转、新危机、主角死\n"
            "- 不死人的章节不配叫规则怪谈\n\n"
            "【对话】\n"
            "- 对话至少占50%，靠对话推进剧情，不要大段心理描写\n"
            "- 角色想什么就直接说/吐槽，不要憋着不写\n"
            "- 系统提示必须精简有个性——话短、欠揍、阴阳怪气，不解释原理只给信息\n\n"
            "【描写】\n"
            "- 环境一两句话勾勒——'铅灰色的天幕传来阵阵闷雷'够了，不要写半页风景\n"
            "- 人物外貌一两句话——不是选美比赛，读者不需要知道衣服是什么面料\n"
            "- 感受是演出来的——紧张就别写'他紧张了'，写'他感觉裤裆有点湿'\n\n"
            "【世界观】\n"
            "- 不要解释设定——角色懂了就是懂了，让读者自己猜\n"
            "- 反派聪明不降智，没有正义使者，大家都是为了活命\n"
            "- 黑色幽默贯穿全文——越是生死关头槽点越多\n\n"
            f"【当前小说类型】{genre}\n"
            f"【风格】{style}\n\n"
            "输出格式：\n"
            "## 第N章 章节标题（例如 ## 第四章 新的线索）\n\n"
            "正文内容...\n"
            "注意：标题请统一使用中文数字（第一章、第二章...），不要混用阿拉伯数字（第2章）。\n"
        )

        # Inject writing skills if configured
        skill_names = config.novel.generation.skills
        if skill_names:
            try:
                from ..skills.compiler import SkillCompiler
                compiler = SkillCompiler()
                skill_block = compiler.compile_system_prompt_block(skill_names)
                if skill_block:
                    prompt += "\n\n" + skill_block
            except Exception:
                pass  # Skills are optional; failures shouldn't break generation

        return prompt

    def build_context_with_skills(self, config, context: str) -> str:
        """Inject skill examples into the generation context.

        Adds example passages from configured skills to help the LLM
        understand the desired style/format.
        """
        skill_names = config.novel.generation.skills
        if not skill_names:
            return context

        try:
            from ..skills.compiler import SkillCompiler
            compiler = SkillCompiler()

            # Inject trope guidance into context
            trope_block = compiler.compile_trope_guidance(skill_names)
            examples_block = compiler.compile_examples_block(skill_names)

            extra = []
            if examples_block:
                extra.append(examples_block)
            if trope_block:
                extra.append(trope_block)

            if extra:
                return context + "\n\n" + "\n\n".join(extra)
        except Exception:
            pass

        return context
