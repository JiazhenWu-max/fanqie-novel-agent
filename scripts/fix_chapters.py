"""Fix chapter ordering and convert traditional to simplified Chinese."""
import json
import re
from pathlib import Path
from zhconv import convert

chapters_dir = Path("/Users/william_wu/fanqie-novel-agent/skills/references/規則怪談：無所謂，系統會出手/chapters")

# Read all chapter files
chapters = []
for f in sorted(chapters_dir.glob("*.json")):
    data = json.loads(f.read_text(encoding="utf-8"))
    title = data["title"]
    
    # Remove (1/2) page suffix
    title = re.sub(r"\s*\([0-9/]+\)\s*", "", title)
    
    # Extract chapter number
    m = re.search(r"第(\d+)章", title)
    ch_num = int(m.group(1)) if m else data["chapter_number"]
    
    # Convert traditional to simplified
    content_simp = convert(data["content"], "zh-cn")
    title_simp = convert(title, "zh-cn")
    
    chapters.append({
        "chapter_number": ch_num,
        "title": title_simp,
        "content": content_simp,
        "word_count": len(content_simp),
        "_file": f,
    })

# Delete old files
for ch in chapters:
    ch["_file"].unlink()

# Sort by chapter number
chapters.sort(key=lambda x: x["chapter_number"])

# Save with correct numbering
for ch in chapters:
    out_path = chapters_dir / f"{ch['chapter_number']:04d}.json"
    out_path.write_text(
        json.dumps(
            {k: v for k, v in ch.items() if not k.startswith("_")},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"  Ch{ch['chapter_number']:4d}: {ch['title'][:30]} ({ch['word_count']}字)")

print(f"\nTotal: {len(chapters)} chapters")
