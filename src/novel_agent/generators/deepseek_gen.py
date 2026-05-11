"""DeepSeek API client — chapter generation with continuity.

Uses the OpenAI-compatible DeepSeek API to generate novel chapters.

Key features:
- Dynamic system prompt from config
- Context injection (world state + memory + previous chapters)
- Streaming output with progress display
- Smart chapter title generation
- Error handling + retry logic
- Summary extraction after generation
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from openai import OpenAI

from ..config import AppConfig
from ..core.chapter import Chapter
from ..core.novel_state import NovelState, WorldEvent
from ..memory.novel_memory import NovelMemory

# Import Rich conditionally (it's in the deps)
try:
    from rich.console import Console
    from rich.progress import Progress, SpinnerColumn, TextColumn

    _HAVE_RICH = True
except ImportError:
    _HAVE_RICH = False


# ---------------------------------------------------------------------------
# Retry helper
# ---------------------------------------------------------------------------


def _retry_on_error(
    fn,
    max_retries: int = 3,
    base_delay: float = 2.0,
    backoff: float = 2.0,
) -> Any:
    """Retry *fn* on failure with exponential backoff."""
    last_exc = None
    for attempt in range(max_retries):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                delay = base_delay * (backoff ** attempt)
                time.sleep(delay)
    raise last_exc  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Chapter generator
# ---------------------------------------------------------------------------


class DeepSeekGenerator:
    """Generates novel chapters using DeepSeek's API.

    Args:
        config: Loaded AppConfig with LLM settings.
        novel_state: Current NovelState for this novel.
        memory: NovelMemory manager for context building.
    """

    def __init__(
        self,
        config: AppConfig,
        novel_state: NovelState,
        memory: NovelMemory,
    ):
        self.config = config
        self.novel_state = novel_state
        self.memory = memory
        self.console = Console() if _HAVE_RICH else None

        # Build the OpenAI client pointed at DeepSeek
        self.client = OpenAI(
            api_key=config.llm.api_key,
            base_url="https://api.deepseek.com",
        )

    # ------------------------------------------------------------------
    # Chapter generation
    # ------------------------------------------------------------------

    def generate_chapter(self, novels_dir: str = "novels") -> Chapter:
        """Generate the next chapter in the novel.

        This is the main entry point — it:
        1. Builds the context from memory + state
        2. Calls DeepSeek with streaming
        3. Parses the response into title and content
        4. Creates a Chapter object with summary
        5. Updates the novel state
        6. Saves everything to disk

        Returns:
            The generated Chapter.
        """
        chapter_number = self.novel_state.current_chapter + 1

        # --- Build prompts ---
        system_prompt = self.memory.build_system_prompt(self.config)
        context, _estimated_tokens = self.memory.get_context_for_generation(
            self.config, novels_dir
        )
        # Inject skill examples/templates into context
        context = self.memory.build_context_with_skills(self.config, context)

        # --- Call DeepSeek ---
        if self.console:
            self.console.print(
                f"\n[bold cyan]📝 正在生成第{chapter_number}章...[/]"
            )

        response_text = self._call_deepseek(system_prompt, context)

        # --- Parse title and content ---
        title, content = self._parse_chapter(response_text, chapter_number)

        # --- Generate summary via LLM ---
        summary = self._generate_summary(content)

        # --- Build Chapter object ---
        chapter = Chapter(
            chapter_number=chapter_number,
            title=title,
            content=content,
            word_count=len(content),
            summary=summary,
            generated_at=datetime.now(),
        )

        # --- Update novel state ---
        self._update_state(chapter, content)

        # --- Persist ---
        state_path = self.novel_state.save(novels_dir)
        # Use novel title (not chapter title) for directory name
        chapter_path = chapter.save(novels_dir, novel_title=self.config.novel.title)

        if self.console:
            self.console.print(
                f"[green]✅ 第{chapter_number}章生成完成！[/]"
                f"\n   📄 {chapter.title}"
                f"\n   📊 {chapter.word_count}字"
                f"\n   💾 {chapter_path}"
            )

        return chapter

    def _call_deepseek(self, system_prompt: str, context: str) -> str:
        """Make the actual DeepSeek API call with streaming."""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": context},
        ]

        def _do_call() -> str:
            return self._stream_response(messages)

        return _retry_on_error(_do_call)

    def _stream_response(self, messages: List[Dict[str, str]]) -> str:
        """Stream the response from DeepSeek, showing a progress indicator."""
        collected: List[str] = []

        if self.console and _HAVE_RICH:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                transient=True,
            ) as progress:
                progress.add_task(description="DeepSeek 生成中...", total=None)
                response = self.client.chat.completions.create(
                    model=self.config.llm.model,
                    messages=messages,
                    temperature=self.config.llm.temperature,
                    max_tokens=self.config.llm.max_tokens,
                    stream=True,
                )
                for chunk in response:
                    delta = chunk.choices[0].delta if chunk.choices else None
                    if delta and delta.content:
                        collected.append(delta.content)
        else:
            # Fallback: show dots
            response = self.client.chat.completions.create(
                model=self.config.llm.model,
                messages=messages,
                temperature=self.config.llm.temperature,
                max_tokens=self.config.llm.max_tokens,
                stream=True,
            )
            sys.stdout.write("生成中")
            sys.stdout.flush()
            for chunk in response:
                delta = chunk.choices[0].delta if chunk.choices else None
                if delta and delta.content:
                    collected.append(delta.content)
                    sys.stdout.write(".")
                    sys.stdout.flush()
            sys.stdout.write("\n")

        return "".join(collected)

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def _parse_chapter(self, text: str, chapter_number: int) -> Tuple[str, str]:
        """Extract title and content from the LLM output.

        Expected format:
        ```
        ## 章节标题

        正文内容...
        ```

        Falls back gracefully if the LLM deviates from format.

        Also normalizes the title: sanitizes characters unsafe for filenames
        and standardizes chapter number prefix (e.g. "第2章" → "第二章").
        """
        text = text.strip()

        # Try to find ## title
        title_match = re.search(r"^##\s+(.+)$", text, re.MULTILINE)
        if title_match:
            title = title_match.group(1).strip()
            # Content is everything after the title line
            content = text[title_match.end() :].strip()
        else:
            # Fallback: first line as title
            lines = text.split("\n", 1)
            if len(lines) > 1 and len(lines[0]) < 100:
                title = lines[0].strip().replace("#", "").strip()
                content = lines[1].strip()
            else:
                title = f"第{chapter_number}章"
                content = text

        # Normalize title: strip unsafe filename chars (including newlines)
        title = re.sub(r"[\n\r\t/\\:*?\"<>|]", "", title)
        # Standardize chapter numbering: "第N章" (Arabic numbers) → "第N章" (Chinese numbers)
        # Actually, just normalize the number prefix to use Chinese numerals
        cn_digits = "零一二三四五六七八九十百千万亿"
        # Keep the title as-is for display but ensure no newlines/cruft
        title = title.strip()
        # Replace Arabic chapter numbers with Chinese equivalent for consistency
        title = self._normalize_chapter_number(title, chapter_number)

        return title, content

    @staticmethod
    def _normalize_chapter_number(title: str, chapter_number: int) -> str:
        """Normalize chapter number prefix to use Chinese numerals consistently.
        
        E.g.: "第2章 白大褂的规则" → "第二章 白大褂的规则"
               "第3章" → "第三章"
        """
        cn_map = {str(i): cn for i, cn in enumerate("一二三四五六七八九十")}
        # Match patterns like 第N章, 第N节, 第十章, Chapter N
        m = re.match(r"第(\d+)章", title)
        if m:
            num_str = m.group(1)
            # Convert multi-digit numbers
            cn_parts = []
            for ch in num_str:
                # For simple cases: 1-10, 20, 30... 100, 1000
                digit = int(ch)
                cn_parts.append(cn_map.get(str(digit), ch))
            cn_num = "".join(cn_parts)
            title = f"第{cn_num}章" + title[m.end():]
        return title

    def _generate_summary(self, content: str) -> str:
        """Generate a short summary of the generated chapter.

        We use a separate lightweight DeepSeek call to summarise.
        If that fails, we fall back to extractive summarisation.
        """
        try:
            # Only attempt LLM summary if content is long enough
            if len(content) < 200:
                return content[:80] + "..." if len(content) > 80 else content

            summary_prompt = (
                f"用一句话概括以下小说章节的核心情节（不超过50字）：\n\n{content[:2000]}"
            )
            response = self.client.chat.completions.create(
                model=self.config.llm.model,
                messages=[
                    {"role": "system", "content": "你是一个小说摘要助手。用一句话概括章节核心情节，50字以内。"},
                    {"role": "user", "content": summary_prompt},
                ],
                temperature=0.3,
                max_tokens=100,
            )
            summary = response.choices[0].message.content.strip()
            # Guard against empty API responses
            if not summary:
                return content[:80] + "..." if len(content) > 80 else content
            if len(summary) > 100:
                summary = summary[:97] + "..."
            return summary
        except Exception:
            # Fallback: extractive
            return content[:80] + "..." if len(content) > 80 else content

    # ------------------------------------------------------------------
    # State updates
    # ------------------------------------------------------------------

    def _update_state(self, chapter: Chapter, content: str) -> None:
        """Update the novel state after generating a chapter.

        Uses a lightweight LLM call to extract:
        - New characters introduced
        - Power level changes
        - World events
        - Skill/item acquisitions

        If the LLM call fails, still updates basic counters.
        """
        self.novel_state.add_summary(chapter.chapter_number, chapter.summary)
        self.novel_state.advance_chapter(chapter.chapter_number, len(content))

        # Optionally: use LLM to extract structured updates
        try:
            updates = self._extract_state_updates(chapter)
            self._apply_state_updates(updates)
        except Exception:
            pass  # Non-critical; basic state is already updated

    def _extract_state_updates(self, chapter: Chapter) -> dict:
        """Ask DeepSeek to extract state changes from a chapter."""
        prompt = (
            f"分析以下小说章节，提取信息以JSON格式返回：\n\n"
            f"章节：{chapter.title}\n"
            f"内容：{chapter.content[:3000]}\n\n"
            f"返回格式（JSON）：\n"
            f"{{\n"
            f'  "power_breakthrough": "新境界或null",\n'
            f'  "new_skills": ["新技能名称"],\n'
            f'  "new_items": ["新物品名称"],\n'
            f'  "new_characters": [{{"name": "", "role": "", "description": ""}}],\n'
            f'  "world_events": [{{"event_type": "", "description": "", "permanent": true/false}}],\n'
            f'  "plot_advancement": "剧情进展描述"\n'
            f"}}\n\n"
            f"如果没有变化，对应字段返回空数组或null。"
        )

        response = self.client.chat.completions.create(
            model=self.config.llm.model,
            messages=[
                {
                    "role": "system",
                    "content": "你是一个小说分析助手。提取章节中的关键变化，以JSON格式输出。只输出JSON，不要其他文字。",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=500,
        )

        raw = response.choices[0].message.content.strip()
        # Try to extract JSON from the response
        json_match = re.search(r"\{.*\}", raw, re.DOTALL)
        if json_match:
            return json.loads(json_match.group(0))
        return {}

    def _apply_state_updates(self, updates: dict) -> None:
        """Apply the extracted state updates to the NovelState."""
        chapter_num = self.novel_state.current_chapter

        # Power breakthrough
        if updates.get("power_breakthrough") and updates["power_breakthrough"] != "null":
            self.novel_state.update_protagonist_power(updates["power_breakthrough"])

        # New skills
        for skill in updates.get("new_skills", []):
            self.novel_state.set_protagonist_skill(skill)

        # New items
        for item in updates.get("new_items", []):
            self.novel_state.set_protagonist_item(item)

        # New characters
        for ch in updates.get("new_characters", []):
            from ..core.novel_state import CharacterState
            self.novel_state.register_character(
                CharacterState(
                    name=ch.get("name", "未知"),
                    role=ch.get("role", "配角"),
                    description=ch.get("description", ""),
                    last_appearance=chapter_num,
                )
            )

        # World events
        for evt in updates.get("world_events", []):
            self.novel_state.add_world_event(
                WorldEvent(
                    chapter=chapter_num,
                    event_type=evt.get("event_type", "事件"),
                    description=evt.get("description", ""),
                    permanent_change=evt.get("permanent", False),
                )
            )

    # ------------------------------------------------------------------
    # Batch generation
    # ------------------------------------------------------------------

    def generate_chapters(
        self,
        count: int,
        novels_dir: str = "novels",
        start: int = 0,
    ) -> List[Chapter]:
        """Generate multiple chapters in sequence.

        Args:
            count: Number of chapters to generate.
            novels_dir: Base directory for novel storage.
            start: Override starting chapter number (0 = use current).

        Returns:
            List of generated Chapter objects.
        """
        chapters: List[Chapter] = []
        for i in range(count):
            chapter = self.generate_chapter(novels_dir)
            chapters.append(chapter)
        return chapters
