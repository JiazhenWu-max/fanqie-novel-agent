"""Fanqie Novel (番茄小说) publisher — Playwright-based browser automation.

This module uses Playwright to automate the Fanqie author platform
(https://author.fanqienovel.com/) for:

1. **Login** — Navigate to login page, prompt user for credentials/captcha
2. **Create novel** — Fill in novel info (title, description, genre, tags)
3. **Upload chapter** — Paste chapter title + content, submit
4. **Publish** — Complete the publishing workflow

Since Fanqie has no public API, we use browser automation. Captcha handling
is manual — the tool pauses and prompts the user to solve it.

Cookie persistence: Browser cookies are saved to a local file so you only
need to login once. Subsequent runs restore the session automatically.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..config import AppConfig
from ..core.chapter import Chapter

try:
    from rich.console import Console
    from rich.prompt import Prompt

    _HAVE_RICH = True
except ImportError:
    _HAVE_RICH = False

# ---------------------------------------------------------------------------
# Cookie storage
# ---------------------------------------------------------------------------

COOKIE_DIR = Path.home() / ".fanqie-novel"
COOKIE_FILE = COOKIE_DIR / "browser_cookies.json"
AUTO_MODE_FILE = COOKIE_DIR / ".auto_mode"


def _set_auto_mode(enabled: bool = True) -> None:
    """Mark that we're running in auto/batch mode (no user prompts)."""
    COOKIE_DIR.mkdir(parents=True, exist_ok=True)
    if enabled:
        AUTO_MODE_FILE.write_text("1")
    else:
        AUTO_MODE_FILE.unlink(missing_ok=True)


def _is_auto_mode() -> bool:
    return AUTO_MODE_FILE.exists()


# ---------------------------------------------------------------------------
# Browser state
# ---------------------------------------------------------------------------


class _BrowserState:
    """Tracks the current browser session state for Fanqie."""

    LOGGED_OUT = "logged_out"
    NEEDS_LOGIN = "needs_login"
    LOGGED_IN = "logged_in"
    ON_NOVEL_LIST = "on_novel_list"
    ON_NOVEL_CREATE = "on_novel_create"
    ON_CHAPTER_EDITOR = "on_chapter_editor"

    def __init__(self):
        self.state: str = self.LOGGED_OUT
        self.page = None
        self.context = None
        self.browser = None
        self.playwright = None
        self.is_new_novel: bool = False  # True if we created this novel

    def close(self):
        """Clean up browser resources and persist cookies."""
        self._save_cookies()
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

    def _save_cookies(self) -> None:
        """Persist browser cookies to disk."""
        if self.context is None:
            return
        try:
            COOKIE_DIR.mkdir(parents=True, exist_ok=True)
            cookies = self.context.cookies()
            COOKIE_FILE.write_text(
                json.dumps(cookies, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _load_cookies(self) -> Optional[list]:
        """Load previously saved cookies from disk."""
        if not COOKIE_FILE.exists():
            return None
        try:
            return json.loads(COOKIE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return None


# Global browser state (we reuse the session across calls)
_bs = _BrowserState()


# ---------------------------------------------------------------------------
# Main publisher class
# ---------------------------------------------------------------------------


class FanqiePublisher:
    """Publishes novel chapters to Fanqie Novel (番茄小说) using Playwright.

    Usage::

        pub = FanqiePublisher(config)
        pub.login()
        pub.ensure_novel_created()
        pub.upload_chapter(chapter)
        pub.close()
    """

    def __init__(self, config: AppConfig):
        self.config = config
        self.console = Console() if _HAVE_RICH else None

    # ------------------------------------------------------------------
    # Browser lifecycle
    # ------------------------------------------------------------------

    def _ensure_browser(self):
        """Ensure we have a browser page open."""
        if _bs.page is not None:
            return _bs.page

        from playwright.sync_api import sync_playwright

        _bs.playwright = sync_playwright().start()
        _bs.browser = _bs.playwright.chromium.launch(headless=False)
        _bs.context = _bs.browser.new_context(
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            viewport={"width": 1280, "height": 800},
        )
        _bs.page = _bs.context.new_page()

        # Restore saved cookies
        saved_cookies = _bs._load_cookies()
        if saved_cookies:
            try:
                _bs.context.add_cookies(saved_cookies)
                _bs.state = _bs.LOGGED_IN
                self._msg("🍪 已恢复登录状态", "cyan")
            except Exception:
                _bs.state = _bs.LOGGED_OUT
        else:
            _bs.state = _bs.LOGGED_OUT

        return _bs.page

    def close(self):
        """Close the browser session."""
        _bs.close()

    def _msg(self, text: str, style: str = "white") -> None:
        """Print a message (with Rich if available)."""
        if self.console:
            self.console.print(f"[{style}]{text}[/]")
        else:
            print(text)

    def _input(self, prompt: str) -> str:
        """Prompt user for input. Uses print+input for reliability."""
        print(prompt)
        return input("> ")

    # ------------------------------------------------------------------
    # Login
    # ------------------------------------------------------------------

    def login(self) -> None:
        """Log into the Fanqie author platform.

        Steps:
        1. Try restoring saved cookies first (if they work, skip login)
        2. Otherwise navigate to the login page
        3. Wait for the user to scan QR code or enter credentials manually
        4. Detect successful login by URL change
        5. Save cookies for future sessions

        The browser opens visibly — the user must handle any captcha/QR scan.
        """
        page = self._ensure_browser()

        # If cookies restored successfully, verify they still work
        if _bs.state == _bs.LOGGED_IN:
            try:
                page.goto("https://fanqienovel.com/writer/zone", wait_until="domcontentloaded", timeout=15000)
                time.sleep(1)
                if "login" not in page.url.lower():
                    self._msg("✅ 已使用保存的登录状态", "green")
                    return
            except Exception:
                pass
            # Cookies expired, re-login
            _bs.state = _bs.LOGGED_OUT

        login_url = self.config.publish.fanqie.login_url

        self._msg(f"🌐 正在打开番茄小说作者后台...", "cyan")
        page.goto(login_url, wait_until="domcontentloaded")
        time.sleep(2)

        print()
        self._msg("═══════════════════════════════════════════════", "yellow")
        self._msg("  请在弹出的浏览器窗口中完成登录:", "yellow")
        self._msg("   1. 使用微信/手机号扫码或账号密码登录", "yellow")
        self._msg("   2. 如果出现验证码，请手动完成验证", "yellow")
        self._msg("   ⏳ 登录完成后，在此按 Enter 继续...", "yellow")
        self._msg("═══════════════════════════════════════════════", "yellow")
        print()

        self._input("按 Enter 确认已登录...")

        # Save cookies for next time
        _bs._save_cookies()
        _bs.state = _bs.LOGGED_IN
        self._msg("✅ 登录成功！(Cookie已保存，下次自动登录)", "green")

    def check_login_status(self) -> bool:
        """Check if the current page indicates we're logged in.

        Returns True if we detect the author dashboard.
        """
        page = _bs.page
        if page is None:
            return False

        try:
            current_url = page.url
            # After login, the URL typically contains /writer/ or /author/
            return "author" in current_url or "writer" in current_url
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Create novel
    # ------------------------------------------------------------------

    def ensure_novel_created(self) -> bool:
        """Create the novel on Fanqie if it doesn't already exist.

        Steps:
        1. Navigate to novel management page
        2. Check if our novel already exists
        3. If not, click "创建作品" and fill in the form
        4. Manual review of the final step (AI-generated content notice)

        Returns:
            True if the novel is ready (was created or already existed).
        """
        page = self._ensure_browser()
        title = self.config.novel.title

        self._msg(f"\n📖 检查作品《{title}》是否已创建...", "cyan")

        # Navigate to novel list
        page.goto("https://fanqienovel.com/main/writer/", wait_until="domcontentloaded")
        time.sleep(2)

        # Check if our novel already exists
        if self._novel_exists(title):
            self._msg(f"✅ 作品《{title}》已存在，直接使用", "green")
            _bs.state = _bs.ON_NOVEL_LIST
            _bs.is_new_novel = False
            return True

        # Novel doesn't exist — create it
        return self._create_new_novel()

    def _novel_exists(self, title: str) -> bool:
        """Check if a novel with the given title exists on the platform."""
        page = _bs.page
        if page is None:
            return False

        try:
            # Look for the title on the novel list page
            content = page.content()
            return title in content
        except Exception:
            return False

    def _create_new_novel(self) -> bool:
        """Fill in the create-novel form on Fanqie."""
        page = _bs.page
        config = self.config.novel

        self._msg("🆕 正在创建新作品...", "cyan")

        try:
            # Click "创建作品" button
            create_btn = page.get_by_text("创建作品", exact=True)
            if create_btn.is_visible():
                create_btn.click()
                time.sleep(2)
            else:
                # Fallback: look for other create buttons
                alt = page.get_by_role("button", name="创建").first
                if alt.is_visible():
                    alt.click()
                    time.sleep(2)

            # --- Fill in basic info ---
            self._msg("正在填写作品基本信息...", "cyan")

            # Title input
            title_input = page.locator("input[placeholder*='书名'], input[placeholder*='作品名']").first
            if title_input.is_visible():
                title_input.fill(config.title)
                time.sleep(0.5)

            # Description input (textarea)
            desc_input = page.locator("textarea[placeholder*='简介']").first
            if desc_input.is_visible():
                desc_input.fill(config.description)
                time.sleep(0.5)

            # Genre selection
            self._select_genre(page, config.genre)

            # --- Manual verification for AI-generated content ---
            print()
            self._msg("═══════════════════════════════════════════════", "yellow")
            self._msg("  ⚠️  请手动完成以下操作:", "yellow")
            self._msg("   1. 检查自动填写的信息是否正确", "yellow")
            self._msg("   2. 完成验证码（如有）", "yellow")
            self._msg("   3. 如果弹窗询问AI生成内容，请选择对应选项", "yellow")
            self._msg("   4. 点击确认或提交按钮", "yellow")
            self._msg("   ⏳ 完成后按 Enter 继续...", "yellow")
            self._msg("═══════════════════════════════════════════════", "yellow")
            print()
            self._input("按 Enter 确认已提交作品信息...")

            _bs.state = _bs.ON_NOVEL_LIST
            _bs.is_new_novel = True
            self._msg(f"✅ 作品《{config.title}》创建成功！", "green")
            return True

        except Exception as e:
            self._msg(f"❌ 创建作品失败，请手动创建", "red")
            self._msg(f"错误详情请查看终端输出", "dim")
            self._msg("请手动创建作品后重试。", "yellow")
            return False

    def _select_genre(self, page, genre: str) -> None:
        """Try to select the novel genre from dropdown/radio."""
        try:
            # Common genres on Fanqie
            genre_map = {
                "系统流": "系统流",
                "玄幻": "玄幻",
                "都市": "都市",
                "科幻": "科幻",
                "重生": "重生",
                "穿越": "穿越",
                "游戏": "游戏",
                "仙侠": "仙侠",
                "言情": "言情",
                "历史": "历史",
                "悬疑": "悬疑",
                "轻小说": "轻小说",
            }

            # Try clicking the genre radio/dropdown
            target_genre = genre
            for key, val in genre_map.items():
                if key in genre:
                    target_genre = val
                    break

            genre_elem = page.get_by_text(target_genre, exact=True).first
            if genre_elem.is_visible():
                genre_elem.click()
                time.sleep(0.5)

        except Exception:
            pass  # Non-critical; user can fix manually

    # ------------------------------------------------------------------
    # Chapter upload
    # ------------------------------------------------------------------

    def upload_chapter(self, chapter: Chapter) -> bool:
        """Upload a single chapter to Fanqie.

        Steps:
        1. Navigate to the chapter management page
        2. Click "写章节" or "新建章节" button
        3. Fill in chapter title and content
        4. Click save/submit

        Args:
            chapter: The Chapter to upload.

        Returns:
            True if upload succeeded.
        """
        page = self._ensure_browser()
        novel_id = "7638524860183874584"

        self._msg(
            f"\n📤 正在上传第{chapter.chapter_number}章《{chapter.title}》...",
            "cyan",
        )

        try:
            # Navigate to chapter management
            page.goto(
                f"https://fanqienovel.com/main/writer/chapter-manage/{novel_id}",
                wait_until="domcontentloaded",
            )
            time.sleep(3)

            # 直接用JS点击"写章节"按钮，更可靠
            clicked = page.evaluate("""() => {
                const buttons = document.querySelectorAll('button, a');
                for (const btn of buttons) {
                    const text = btn.textContent.trim();
                    if (text.includes('写章节') || text.includes('新建章节')) {
                        btn.click();
                        return true;
                    }
                }
                return false;
            }""")
            self._msg(f"  点击新建章节按钮: {'✅' if clicked else '❌'}", "dim")
            time.sleep(3)

            # --- Fill chapter title ---
            # 番茄编辑页标题输入：input[placeholder="请输入标题"]
            title_filled = False
            title_selector = 'input[placeholder="请输入标题"]'
            title_input = page.locator(title_selector).first
            if title_input.is_visible():
                page.evaluate("""(args) => {
                    const el = document.querySelector(args.selector);
                    if (el) {
                        el.value = args.text;
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                    }
                }""", {"selector": title_selector, "text": chapter.title})
                title_filled = True
                time.sleep(0.5)

            if not title_filled:
                title_input = page.locator('input[placeholder*="章节名称"]').first
                if title_input.is_visible():
                    title_input.fill(chapter.title)
                    title_filled = True
                time.sleep(0.5)

            # --- Fill chapter content ---
            content = chapter.content

            # Try multiple editor detection strategies
            filled = False

            # Strategy 1: ProseMirror editor - use JS dispatch to insert text
            prose_selector = "div.ProseMirror[contenteditable='true']"
            prose = page.locator(prose_selector).first
            if prose.is_visible():
                # ProseMirror不能直接fill，用evaluate传参方式安全插入
                page.evaluate("""(args) => {
                    const el = document.querySelector(args.selector);
                    if (!el) return;
                    el.innerHTML = '';
                    const paragraphs = args.text.split('\\n\\n');
                    for (const p of paragraphs) {
                        if (!p.trim()) continue;
                        const pEl = document.createElement('p');
                        pEl.textContent = p.trim();
                        el.appendChild(pEl);
                    }
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                }""", {"selector": prose_selector, "text": content})
                filled = True
                time.sleep(1)

            if not filled:
                # Strategy 2: ContentEditable div (老版本)
                editor = page.locator("[contenteditable='true']").first
                if editor.is_visible():
                    editor.fill(content)
                    filled = True

            if not filled:
                # Strategy 2: Quill editor
                quill = page.locator(".ql-editor").first
                if quill.is_visible():
                    quill.fill(content)
                    filled = True

            if not filled:
                # Strategy 3: Textarea
                textarea = page.locator("textarea").first
                if textarea.is_visible():
                    textarea.fill(content)
                    filled = True

            if not filled:
                # Strategy 4: Iframe rich text editor
                editor_frame = page.frame_locator("iframe").first
                if editor_frame:
                    try:
                        editable = editor_frame.locator("[contenteditable='true']").first
                        if editable.is_visible():
                            editable.fill(content)
                            filled = True
                    except Exception:
                        pass

            if not filled:
                # Strategy 5: JS eval fallback
                page.evaluate(
                    """(text) => {
                        const el = document.querySelector('[contenteditable="true"], .ql-editor, .editor-content, textarea');
                        if (el) {
                            if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
                                el.value = text;
                            } else {
                                el.textContent = text;
                            }
                        }
                    }""",
                    content,
                )

            time.sleep(1)

            # --- Save/Publish ---
            self._msg("正在保存章节...", "cyan")

            # 番茄当前版本：先点"下一步"，再点"保存并发布"或"发布"
            next_btn = page.get_by_text("下一步").first
            self._msg(f"  查找「下一步」按钮: 可见={next_btn.is_visible()}", "dim")
            if next_btn.is_visible():
                next_btn.click()
                self._msg("  ✅ 已点击下一步", "dim")
                time.sleep(3)
            else:
                self._msg("  ⚠️ 找不到「下一步」按钮，尝试直接找保存按钮", "yellow")

            # 点下一步之后可能进入发布页面，找各种可能的保存/发布按钮
            save_btn = page.get_by_text("保存并发布").first
            self._msg(f"  查找「保存并发布」: 可见={save_btn.is_visible()}", "dim")
            if not save_btn.is_visible():
                save_btn = page.get_by_text("发布").first
            if not save_btn.is_visible():
                save_btn = page.get_by_text("保存").first
            if not save_btn.is_visible():
                save_btn = page.get_by_role("button", name="保存").first
            if not save_btn.is_visible():
                save_btn = page.get_by_role("button", name="发布").first

            if save_btn.is_visible():
                save_btn.click()
                time.sleep(3)
            else:
                self._msg("⚠️  未找到保存按钮，可能已自动保存", "yellow")
                time.sleep(2)

            # In auto/batch mode, skip manual verification
            if not _is_auto_mode():
                print()
                self._msg("═══════════════════════════════════════════════", "yellow")
                self._msg(f"  请检查第{chapter.chapter_number}章的内容是否正确", "yellow")
                self._msg("  完成验证/保存后，按 Enter 继续...", "yellow")
                self._msg("═══════════════════════════════════════════════", "yellow")
                print()
                self._input("按 Enter 确认...")
            else:
                self._msg(
                    f"  第{chapter.chapter_number}章已保存 (批量模式)",
                    "dim white",
                )

            self._msg(
                f"✅ 第{chapter.chapter_number}章《{chapter.title}》上传完成！",
                "green",
            )
            return True

        except Exception as e:
            self._msg(f"❌ 上传第{chapter.chapter_number}章失败: {str(e)[:100]}", "red")
            return False

    # ------------------------------------------------------------------
    # Batch operations
    # ------------------------------------------------------------------

    def upload_chapters(self, chapters: List[Chapter]) -> Dict[int, bool]:
        """Upload multiple chapters in sequence.

        Args:
            chapters: List of Chapter objects.

        Returns:
            Dict mapping chapter_number -> success_status.
        """
        results: Dict[int, bool] = {}
        for chapter in chapters:
            success = self.upload_chapter(chapter)
            results[chapter.chapter_number] = success
        return results

    def publish_all(self, chapters: List[Chapter]) -> None:
        """Full publish workflow: login -> create novel -> upload all chapters.

        If uploading more than 1 chapter, automatically switches to batch mode
        which skips per-chapter manual verification prompts.

        Args:
            chapters: All chapters to publish.
        """
        self._msg("\n🚀 开始发布流程...", "bold cyan")

        self.login()
        # Novel already created manually, skip ensure_novel_created

        if not chapters:
            self._msg("⚠️  没有章节需要上传", "yellow")
            return

        is_batch = len(chapters) > 1
        if is_batch:
            _set_auto_mode(True)
            self._msg(f"📤 批量上传 {len(chapters)} 个章节...", "cyan")
        else:
            self._msg(f"📤 准备上传 1 个章节...", "cyan")

        success_count = 0
        fail_count = 0

        for chapter in chapters:
            if self.upload_chapter(chapter):
                success_count += 1
            else:
                fail_count += 1

        self._msg(
            f"\n📊 发布完成: {success_count}成功 / {fail_count}失败",
            "bold green" if fail_count == 0 else "bold yellow",
        )
