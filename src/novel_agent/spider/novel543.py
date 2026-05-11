"""Novel543 spider — crawls novels from novel543.com with clean text.
No font obfuscation, no captcha. Simple and fast.
"""
import json
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

SKILLS_DIR = Path("skills")
REFERENCES_DIR = SKILLS_DIR / "references"


class Novel543Spider:
    """Crawls novels from novel543.com."""

    BASE_URL = "https://www.novel543.com"

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        })

    # ------------------------------------------------------------------
    # Get novel info
    # ------------------------------------------------------------------

    def get_novel_info(self, book_url: str) -> Dict:
        """Get novel metadata and chapter list."""
        resp = self.session.get(book_url)
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        # Title
        title_tag = soup.select_one("h1.title") or soup.select_one("h1")
        title = title_tag.get_text(strip=True) if title_tag else "Unknown"

        # Author
        author = ""
        for p in soup.select("p"):
            text = p.get_text()
            if "作者" in text:
                m = re.search(r"作者[：:]\s*(\S+)", text)
                if m:
                    author = m.group(1)
                break

        # Description
        desc = ""
        for p in soup.select("p"):
            text = p.get_text(strip=True)
            if len(text) > 50 and "慈航" in text or "陈风" in text or "穿越" in text:
                desc = text
                break

        # Chapter list - extract from the page
        chapters = []
        for a in soup.select("a[href*='/0401675999/8096_']"):
            href = a.get("href", "")
            text = a.get_text(strip=True)
            if href and text and "章" in text:
                full_url = href if href.startswith("http") else self.BASE_URL + href
                if full_url not in [c["url"] for c in chapters]:
                    chapters.append({"title": text, "url": full_url})

        # Also get from dir page
        dir_url = book_url.rstrip("/") + "/dir"
        resp2 = self.session.get(dir_url)
        resp2.encoding = "utf-8"
        soup2 = BeautifulSoup(resp2.text, "html.parser")

        dir_chapters = []
        for a in soup2.select("a[href*='8096_']"):
            href = a.get("href", "")
            text = a.get_text(strip=True)
            if href and text and ("章" in text or "第" in text):
                full_url = href if href.startswith("http") else self.BASE_URL + href
                if full_url not in [c["url"] for c in dir_chapters]:
                    dir_chapters.append({"title": text, "url": full_url})

        # Use dir page chapters if they have more
        if len(dir_chapters) > len(chapters):
            chapters = dir_chapters

        return {
            "title": title,
            "author": author,
            "description": desc,
            "url": book_url,
            "total_chapters": len(chapters),
            "chapters": chapters,
        }

    # ------------------------------------------------------------------
    # Fetch single chapter
    # ------------------------------------------------------------------

    def fetch_chapter(self, url: str, chapter_num: int) -> Optional[Dict]:
        """Fetch a single chapter's content."""
        try:
            resp = self.session.get(url)
            resp.encoding = "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")

            # Title
            h1 = soup.select_one("h1")
            title = h1.get_text(strip=True) if h1 else f"第{chapter_num}章"

            # Content - get all paragraphs
            content_parts = []
            for p in soup.select("p"):
                text = p.get_text(strip=True)
                if text and "温馨提示" not in text and "加入书架" not in text:
                    content_parts.append(text)

            content = "\n\n".join(content_parts)
            if not content:
                return None

            # Some chapters are split into 2 pages (8096_1.html + 8096_1_2.html)
            # Check if there's a next page
            next_link = soup.select_one("a:contains('下一章')")
            next_url = None
            if next_link:
                href = next_link.get("href", "")
                if href and "_2" in href:
                    next_url = self.BASE_URL + href if href.startswith("/") else href

            if next_url:
                time.sleep(0.5)
                try:
                    resp2 = self.session.get(next_url)
                    resp2.encoding = "utf-8"
                    soup2 = BeautifulSoup(resp2.text, "html.parser")
                    for p in soup2.select("p"):
                        text = p.get_text(strip=True)
                        if text and "温馨提示" not in text and "加入书架" not in text:
                            content_parts.append(text)
                    content = "\n\n".join(content_parts)
                except:
                    pass

            return {
                "chapter_number": chapter_num,
                "title": title,
                "content": content,
                "word_count": len(content),
            }

        except Exception as e:
            print(f"  Error fetching chapter {chapter_num}: {e}")
            return None

    # ------------------------------------------------------------------
    # Full crawl
    # ------------------------------------------------------------------

    def crawl_novel(self, book_url: str, max_chapters: int = 0,
                    start_from: int = 0) -> Optional[Path]:
        """Crawl the full novel."""
        print(f"📖 Fetching novel info from {book_url}")
        info = self.get_novel_info(book_url)
        print(f"   Title: {info['title']}")
        print(f"   Author: {info['author']}")
        print(f"   Chapters: {info['total_chapters']}")

        title_slug = re.sub(r'[\\/:*?"<>|]', "_", info["title"])
        out_dir = REFERENCES_DIR / title_slug
        chapters_dir = out_dir / "chapters"
        chapters_dir.mkdir(parents=True, exist_ok=True)

        chapters = info["chapters"]
        if max_chapters > 0:
            chapters = chapters[:max_chapters]
        if start_from > 0:
            chapters = chapters[start_from:]

        print(f"\n📥 Crawling {len(chapters)} chapters...")

        success = 0
        failed = 0

        for idx, ch in enumerate(chapters):
            chapter_num = idx + 1 + start_from
            url = ch["url"]
            title = ch["title"]

            print(f"  [{chapter_num}/{len(chapters) + start_from}] {title}")

            result = self.fetch_chapter(url, chapter_num)
            if result:
                ch_path = chapters_dir / f"{chapter_num:04d}.json"
                ch_path.write_text(
                    json.dumps(result, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                success += 1
            else:
                failed += 1

            time.sleep(0.3)  # Be nice to the server

        # Save metadata
        metadata = {
            "title": info["title"],
            "author": info["author"],
            "description": info["description"],
            "url": info["url"],
            "total_chapters": info["total_chapters"],
            "crawled": success,
            "failed": failed,
        }
        (out_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        print(f"\n✅ Done! {success} success, {failed} failed")
        print(f"📁 Saved to: {out_dir.resolve()}")
        return out_dir


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.novel543.com/0401675999/"
    max_ch = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    start = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    spider = Novel543Spider()
    spider.crawl_novel(url, max_chapters=max_ch, start_from=start)
