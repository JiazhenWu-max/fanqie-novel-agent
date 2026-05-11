"""Fanqie Novel spider — crawls novels from fanqienovel.com and saves them
for reference/style-copying.

Two modes:

1. **By novel page URL**: ``fanqie-novel spider --url https://fanqienovel.com/page/xxx``
   - Crawls the novel page to get all chapter item IDs
   - Then visits each chapter reader page to extract content
   - Saves as a reference skill under ``skills/references/{novel_name}/``

2. **By search keyword**: ``fanqie-novel spider --search "小说名"``
   - Searches Fanqie for the novel
   - Same crawl flow

Output structure::

    skills/references/{novel_name}/
    ├── metadata.yaml          # Novel info (title, author, description)
    ├── chapters/
    │   ├── 0001.json          # Chapter 1
    │   ├── 0002.json          # Chapter 2
    │   └── ...
    └── reference.yaml         # Skill file ready to use for style imitation
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from rich.console import Console
    from rich.progress import (
        BarColumn,
        Progress,
        SpinnerColumn,
        TextColumn,
        TimeRemainingColumn,
    )
    from rich.prompt import Prompt

    _HAVE_RICH = True
except ImportError:
    _HAVE_RICH = False


# ---------------------------------------------------------------------------
# Console
# ---------------------------------------------------------------------------

_console = Console() if _HAVE_RICH else None


def msg(text: str, style: str = "white") -> None:
    if _console:
        _console.print(f"[{style}]{text}[/]")
    else:
        print(text)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

SKILLS_DIR = Path("skills")
REFERENCES_DIR = SKILLS_DIR / "references"
REFERENCE_SKILLS_DIR = SKILLS_DIR / "references"


def _sanitize_filename(name: str) -> str:
    """Remove characters that are problematic in filenames."""
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip()


def _extract_ssr_data(html: str) -> Optional[dict]:
    """Extract the SSR (server-side rendered) state JSON from the page.

    Fanqie embeds its state in a ``<script>`` tag containing
    ``window.__NUXT__`` or ``window._INITIAL_STATE__``.
    """
    # Try various SSR state patterns
    patterns = [
        r"window\._INITIAL_STATE__\s*=\s*({.*?});\s*</script>",
        r"window\.__NUXT__\s*=\s*({.*?});\s*</script>",
        r"window\.__INITIAL_STATE__\s*=\s*({.*?});\s*</script>",
        r"}\(\)\)\s*</script>\s*<script",  # fallback: IIFE data
    ]

    for pattern in patterns:
        match = re.search(pattern, html, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
    return None


def _extract_reader_content(html: str) -> Optional[str]:
    """Extract chapter content from a reader page.

    Fanqie reader pages embed content in various ways:
    1. A ``<div class="novel-content">`` with paragraphs
    2. SSR state with content in ``page.chapterData``
    3. Plain text in article tags
    """
    # Try SSR state first
    state = _extract_ssr_data(html)
    if state:
        # Navigate through the SSR state tree to find content
        try:
            content = state
            # Common paths in the SSR state
            for key in ["reader", "chapterData", "content"]:
                if isinstance(content, dict) and key in content:
                    content = content[key]
                else:
                    content = None
                    break
            if isinstance(content, str) and len(content) > 50:
                return content
        except Exception:
            pass

        # Try alternative path
        try:
            content = state.get("reader", {}).get("chapterData", {})
            if isinstance(content, dict):
                # The content might be in paragraph array
                paragraphs = content.get("content", "")
                if isinstance(paragraphs, str) and len(paragraphs) > 50:
                    return paragraphs
                # Or as an array of paragraphs
                if isinstance(paragraphs, list):
                    return "\n\n".join(paragraphs)
        except Exception:
            pass

    # Try HTML parsing for content divs
    content_patterns = [
        r'<div[^>]*class="[^"]*novel-content[^"]*"[^>]*>(.*?)</div>',
        r'<article[^>]*>(.*?)</article>',
        r'<div[^>]*class="[^"]*chapter-content[^"]*"[^>]*>(.*?)</div>',
        r'<div[^>]*class="[^"]*read-content[^"]*"[^>]*>(.*?)</div>',
    ]

    for pattern in content_patterns:
        match = re.search(pattern, html, re.DOTALL)
        if match:
            inner = match.group(1)
            # Remove HTML tags
            text = re.sub(r"<[^>]+>", "", inner)
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) > 50:
                return text

    return None


# ---------------------------------------------------------------------------
# Spider
# ---------------------------------------------------------------------------


class FanqieSpider:
    """Crawls Fanqie Novel for reference material.

    Uses Playwright for JavaScript-rendered content.
    """

    def __init__(self, headless: bool = True):
        self.headless = headless
        self.browser = None
        self.context = None
        self.page = None
        self.playwright = None

    # ------------------------------------------------------------------
    # Browser lifecycle
    # ------------------------------------------------------------------

    def _ensure_browser(self):
        """Start Playwright browser if not already running."""
        if self.page is not None:
            return self.page

        from playwright.sync_api import sync_playwright

        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(
            headless=self.headless,
        )
        self.context = self.browser.new_context(
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        self.page = self.context.new_page()
        return self.page

    def close(self):
        """Clean up browser resources."""
        if self.browser:
            try:
                self.browser.close()
            except Exception:
                pass
        if self.playwright:
            try:
                self.playwright.stop()
            except Exception:
                pass
        self.page = None
        self.context = None
        self.browser = None
        self.playwright = None

    # ------------------------------------------------------------------
    # Get chapter list from novel page
    # ------------------------------------------------------------------

    def get_novel_info(self, url: str) -> Dict[str, Any]:
        """Fetch novel metadata and chapter list from the novel page.

        Args:
            url: Fanqie novel page URL (e.g., ``https://fanqienovel.com/page/xxx``)

        Returns:
            Dict with keys: title, author, description, category, chapters (list of item_ids)
        """
        page = self._ensure_browser()
        msg(f"🌐 正在访问小说页面: {url}", "cyan")

        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(3)

        # Get page content
        html = page.content()

        # Extract SSR state
        state = _extract_ssr_data(html)

        info: Dict[str, Any] = {
            "title": "",
            "author": "",
            "description": "",
            "category": "",
            "book_id": "",
            "chapters": [],
        }

        if state:
            page_state = state.get("page", state)
            info["title"] = page_state.get("bookName", "")
            info["author"] = page_state.get("author", "")
            info["description"] = page_state.get("abstract", "")
            info["category"] = page_state.get("category", "")
            info["book_id"] = page_state.get("bookId", "")
            info["chapters"] = page_state.get("itemIds", [])
            info["chapter_total"] = page_state.get("chapterTotal", len(info["chapters"]))

        # Fallback: extract from HTML meta/visible text
        if not info["title"]:
            title_match = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.DOTALL)
            if title_match:
                info["title"] = re.sub(r"<[^>]+>", "", title_match.group(1)).strip()

        if not info["description"]:
            desc_match = re.search(
                r'<meta[^>]*name="description"[^>]*content="([^"]*)"', html
            )
            if desc_match:
                info["description"] = desc_match.group(1)

        # If we got empty mentions, try the JS data
        if not info["chapters"]:
            raw_ids = re.findall(r'"itemIds":\s*\[([^\]]+)\]', html)
            if raw_ids:
                ids_str = raw_ids[0]
                info["chapters"] = [
                    id_.strip().strip('"') for id_ in ids_str.split(",")
                ]

        if not info["title"]:
            # Last resort: extract from URL
            info["title"] = f"novel_{info['book_id']}" if info["book_id"] else "unknown"

        msg(
            f"📖 《{info['title']}》 - {info.get('author', '未知作者')} - "
            f"共{len(info['chapters'])}章",
            "bold cyan",
        )

        return info

    # ------------------------------------------------------------------
    # Crawl a single chapter
    # ------------------------------------------------------------------

    def fetch_chapter(self, item_id: str, chapter_num: int) -> Optional[Dict[str, Any]]:
        """Fetch a single chapter's content from its reader page.

        Args:
            item_id: The Fanqie chapter item ID.
            chapter_num: The chapter number (for output naming).

        Returns:
            Dict with keys: chapter_number, title, content, word_count, or None on failure.
        """
        page = self._ensure_browser()
        url = f"https://fanqienovel.com/reader/{item_id}"

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(1.5)

            html = page.content()

            # Extract title
            title = ""
            title_match = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.DOTALL)
            if title_match:
                title = re.sub(r"<[^>]+>", "", title_match.group(1)).strip()

            # Extract content
            content = _extract_reader_content(html)
            if not content:
                # Try directly from the browser DOM
                try:
                    # Fanqie typically renders in <div class="novel-content"> or similar
                    content_el = page.query_selector(
                        ".novel-content, .chapter-content, article, .read-content"
                    )
                    if content_el:
                        content = content_el.inner_text()
                except Exception:
                    pass

            if not content or len(content) < 50:
                msg(f"  ⚠️ 第{chapter_num}章内容过短或为空", "yellow")
                return None

            return {
                "chapter_number": chapter_num,
                "title": title or f"第{chapter_num}章",
                "content": content.strip(),
                "word_count": len(content.strip()),
            }

        except Exception as e:
            msg(f"  ❌ 第{chapter_num}章抓取失败: {e}", "red")
            return None

    # ------------------------------------------------------------------
    # Full crawl
    # ------------------------------------------------------------------

    def crawl_novel(
        self,
        url: str,
        max_chapters: int = 0,
        start_from: int = 0,
        output_dir: Optional[str] = None,
    ) -> Optional[Path]:
        """Crawl a complete novel from Fanqie.

        Args:
            url: Novel page URL.
            max_chapters: Max chapters to crawl (0 = all).
            start_from: Start from this chapter index (0-based).
            output_dir: Output directory (default: ``skills/references/{title}/``).

        Returns:
            Path to the output directory, or None on failure.
        """
        # Get novel info
        info = self.get_novel_info(url)
        if not info["chapters"]:
            msg("❌ 未能获取章节列表", "red")
            self.close()
            return None

        title_slug = _sanitize_filename(info["title"] or info["book_id"] or "unknown")
        out_dir = Path(output_dir or REFERENCES_DIR / title_slug)
        chapters_dir = out_dir / "chapters"
        chapters_dir.mkdir(parents=True, exist_ok=True)

        # Save novel metadata
        metadata = {
            "title": info["title"],
            "author": info["author"],
            "description": info["description"],
            "category": info["category"],
            "book_id": info["book_id"],
            "total_chapters": len(info["chapters"]),
            "crawled_at": datetime.now().isoformat(),
        }
        (out_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        chapters = info["chapters"]
        if max_chapters > 0:
            chapters = chapters[:max_chapters]
        if start_from > 0:
            chapters = chapters[start_from:]

        if _HAVE_RICH:
            progress = Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
                TimeRemainingColumn(),
            )
            progress.start()
            task = progress.add_task(
                f"📥 正在抓取 {len(chapters)} 章...", total=len(chapters)
            )
        else:
            progress = None
            task = None

        success_count = 0
        fail_count = 0

        for idx, item_id in enumerate(chapters):
            chapter_num = idx + 1 + start_from
            result = self.fetch_chapter(item_id, chapter_num)

            if result:
                # Save chapter
                chapter_path = chapters_dir / f"{chapter_num:04d}.json"
                chapter_path.write_text(
                    json.dumps(result, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                success_count += 1
            else:
                fail_count += 1

            if progress and task is not None:
                progress.update(task, advance=1)

        if progress:
            progress.stop()

        # Generate reference skill file for style imitation
        self._generate_reference_skill(out_dir, info, success_count)

        msg(
            f"\n✅ 抓取完成: {success_count}成功 / {fail_count}失败",
            "bold green" if fail_count == 0 else "bold yellow",
        )
        msg(f"📁 保存路径: {out_dir.resolve()}", "cyan")

        self.close()
        return out_dir

    # ------------------------------------------------------------------
    # Generate reference skill
    # ------------------------------------------------------------------

    def _generate_reference_skill(
        self, out_dir: Path, info: Dict[str, Any], chapter_count: int
    ) -> None:
        """Generate a ``reference.yaml`` skill file for style imitation.

        This creates a skill that can be referenced in a novel config's
        ``generation.skills`` to make the system write in the style of
        the crawled novel.
        """
        title = info.get("title", "参考作品")
        author = info.get("author", "未知")
        category = info.get("category", "")

        yaml_content = (
            f"# 参考作品风格 - {title}\n"
            f"name: ref-{_sanitize_filename(title)[:20]}\n"
            f"type: style\n"
            f'description: "模仿《{title}》（作者：{author}）的写作风格"\n'
            f"version: 1.0.0\n"
            f"\n"
            f"prompt: |\n"
            f"  请模仿《{title}》（作者：{author}）的写作风格创作本章。\n"
            f"  注意保持原作的文风特点、叙事节奏和人物塑造方式。\n"
            f"\n"
            f"rules:\n"
            f'  - "风格参考：{title} - {author}"\n'
            f'  - "字数控制在每章2500-3000字左右"\n'
            f"  - 参考示例片段，保持语言风格一致\n"
            f"\n"
            f"reference:\n"
            f"  novel_title: {title}\n"
            f"  author: {author}\n"
            f"  category: {category}\n"
            f"  chapters_crawled: {chapter_count}\n"
            f"  path: {out_dir.name}\n"
            f"\n"
            f"examples:\n"
        )

        # Add first 3 chapters as examples (truncated)
        chapters_dir = out_dir / "chapters"
        chapter_files = sorted(chapters_dir.glob("*.json"))
        for ch_file in chapter_files[:3]:
            try:
                ch_data = json.loads(ch_file.read_text(encoding="utf-8"))
                content_preview = ch_data.get("content", "")[:800]
                yaml_content += (
                    f'  - title: "{ch_data.get("title", ch_file.stem)}"\n'
                    f"    content: |\n"
                    f"      {content_preview}\n"
                )
            except Exception:
                pass

        (out_dir / "reference.yaml").write_text(yaml_content, encoding="utf-8")
        msg(f"📝 已生成参考技能文件: {out_dir / 'reference.yaml'}", "green")

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search_novel(self, keyword: str) -> List[Dict[str, str]]:
        """Search for a novel on Fanqie by keyword.

        Args:
            keyword: Search term.

        Returns:
            List of dicts with keys: title, author, url, description.
        """
        page = self._ensure_browser()

        # Fanqie doesn't have a simple search API; navigate to search
        search_url = f"https://fanqienovel.com/search?q={keyword}"
        msg(f"🔍 正在搜索: {keyword}", "cyan")
        page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(3)

        html = page.content()

        # Try to extract search results
        results: List[Dict[str, str]] = []

        # SSR state might have search results
        state = _extract_ssr_data(html)
        if state:
            search_state = state.get("search", {})
            book_list = search_state.get("searchBookList", [])
            for book in (book_list or []):
                results.append(
                    {
                        "title": book.get("bookName", ""),
                        "author": book.get("author", ""),
                        "url": f"https://fanqienovel.com/page/{book.get('bookId', '')}",
                        "description": book.get("abstract", ""),
                    }
                )

        # Fallback: extract from HTML links
        if not results:
            links = page.query_selector_all("a[href*='/page/']")
            seen = set()
            for link in links:
                href = link.get_attribute("href")
                if href and href not in seen:
                    seen.add(href)
                    full_url = (
                        f"https://fanqienovel.com{href}"
                        if href.startswith("/")
                        else href
                    )
                    results.append(
                        {
                            "title": link.inner_text().strip(),
                            "url": full_url,
                        }
                    )

        return results
