"""Chapter model and file storage for the novel agent."""

from pydantic import BaseModel, model_validator
from datetime import datetime
from typing import Optional
import json
from pathlib import Path


class Chapter(BaseModel):
    """Represents a single chapter of a novel.

    Stored as JSON under novels/{title}/chapters/{chapter_number:04d}.json
    """

    chapter_number: int
    title: str
    content: str
    word_count: int
    summary: str
    generated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def auto_word_count(cls, data: dict) -> dict:
        """Auto-calculate word_count from content if not set correctly.

        For Chinese text, len(content) gives the character count which is
        the standard measure of "word count" in Chinese writing.
        """
        if isinstance(data, dict):
            content = data.get("content", "")
            # Always recalculate so caller doesn't have to guess
            data["word_count"] = len(content)
        return data

    # ------------------------------------------------------------------
    # Path helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _chapters_dir(novels_dir: str, title: str) -> Path:
        return Path(novels_dir) / title / "chapters"

    @staticmethod
    def _chapter_path(novels_dir: str, title: str, chapter_number: int) -> Path:
        return (
            Path(novels_dir)
            / title
            / "chapters"
            / f"{chapter_number:04d}.json"
        )

    # ------------------------------------------------------------------
    # Instance methods
    # ------------------------------------------------------------------

    def save(self, novels_dir: str = "novels", novel_title: str | None = None) -> Path:
        """Save this chapter as a JSON file.

        Parameters
        ----------
        novels_dir : str
            Base directory under which novels/ directories live.
        novel_title : str | None
            Optional novel title to use as directory name.
            If None, falls back to chapter title (legacy behavior).

        Returns
        -------
        Path
            The absolute path the file was written to.
        """
        dir_key = novel_title if novel_title else self.title
        dst = self._chapter_path(novels_dir, dir_key, self.chapter_number)
        dst.parent.mkdir(parents=True, exist_ok=True)

        # Serialise with datetime ISO formatting
        payload = self.model_dump(mode="json")
        dst.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return dst.resolve()

    # ------------------------------------------------------------------
    # Class methods
    # ------------------------------------------------------------------

    @classmethod
    def load(cls, novels_dir: str, title: str, chapter_number: int) -> "Chapter":
        """Load a single chapter from disk.

        Parameters
        ----------
        novels_dir : str
            Base directory under which novels/ directories live.
        title : str
            Novel title (used as sub-directory name).
        chapter_number : int
            1-based chapter number.

        Returns
        -------
        Chapter
        """
        src = cls._chapter_path(novels_dir, title, chapter_number)
        data = json.loads(src.read_text(encoding="utf-8"))
        return cls(**data)

    @classmethod
    def list_all(cls, novels_dir: str, title: str) -> list[int]:
        """Return a sorted list of chapter numbers that exist on disk.

        Scans ``{novels_dir}/{title}/chapters/`` for ``*.json`` files whose
        stem is a zero-padded integer.
        """
        chapters_dir = cls._chapters_dir(novels_dir, title)
        if not chapters_dir.is_dir():
            return []

        numbers: list[int] = []
        for fpath in chapters_dir.iterdir():
            if fpath.suffix == ".json":
                try:
                    numbers.append(int(fpath.stem))
                except ValueError:
                    continue  # ignore files that aren't numeric stems
        return sorted(numbers)

    @classmethod
    def load_latest(
        cls, novels_dir: str, title: str, n: int = 5
    ) -> list["Chapter"]:
        """Load the most recent *n* chapters (by chapter number)."""
        numbers = cls.list_all(novels_dir, title)
        # Take the last n (largest chapter numbers)
        target_numbers = numbers[-n:] if numbers else []
        return [cls.load(novels_dir, title, num) for num in target_numbers]
