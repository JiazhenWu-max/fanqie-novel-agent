#!/usr/bin/env python3
"""fanqie-novel — CLI entry point for the Fanqie Novel Auto-Generator.

Supports multiple novel configs. Commands:

    fanqie-novel new [--config CONFIG]
        Interactive novel creation wizard (prompts if no config).

    fanqie-novel generate --config CONFIG [--count N]
        Generate the next N chapters for a novel.

    fanqie-novel publish --config CONFIG [--chapters N]
        Upload chapters to Fanqie Novel (if N omitted, uploads all unsent).

    fanqie-novel auto --config CONFIG [--count N]
        Full pipeline: generate + publish in one go.

    fanqie-novel status --config CONFIG
        Show current progress (chapters written, word count, etc.).

    fanqie-novel list
        List all novels with their status.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import AppConfig, NovelConfig, load_config
from .core.chapter import Chapter
from .core.novel_state import NovelState
from .generators.deepseek_gen import DeepSeekGenerator
from .memory.novel_memory import NovelMemory
from .publisher.fanqie_pub import FanqiePublisher

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.prompt import Prompt
    from rich.progress import Progress, SpinnerColumn, TextColumn
    from rich.table import Table
    from rich import print as rprint

    _HAVE_RICH = True
except ImportError:
    _HAVE_RICH = False


# Default novels directory
NOVELS_DIR = "novels"


# ---------------------------------------------------------------------------
# Console helpers
# ---------------------------------------------------------------------------

_console = Console() if _HAVE_RICH else None


def msg(text: str, style: str = "white") -> None:
    if _console:
        _console.print(f"[{style}]{text}[/]")
    else:
        print(text)


def panel(title: str, text: str, style: str = "cyan") -> None:
    if _console:
        _console.print(Panel(text, title=title, border_style=style))
    else:
        print(f"--- {title} ---")
        print(text)
        print("-----------------")


# ---------------------------------------------------------------------------
# NovelName helper
# ---------------------------------------------------------------------------


def _novel_name(config: AppConfig) -> str:
    return config.novel.title


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_new(args: argparse.Namespace) -> None:
    """Create a new novel configuration interactively or from a file."""
    if args.config:
        # Load existing config and show it
        config = load_config(args.config)
        panel(
            "📖 已加载配置",
            f"书名: {config.novel.title}\n"
            f"作者: {config.novel.author}\n"
            f"流派: {config.novel.genre}\n"
            f"目标章节: {config.novel.generation.target_chapters}",
        )
        # Initialize state
        novels_dir = getattr(args, "novels_dir", NOVELS_DIR)
        state = NovelState.from_config(config)
        state.save(novels_dir)
        msg(f"✅ 小说《{config.novel.title}》初始化完成！", "bold green")
        return

    msg("🆕 交互式小说创建向导", "bold cyan")
    msg("请填写以下信息（直接按 Enter 使用默认值）:", "white")

    # Novel basic info
    title = Prompt.ask("  小说名称") if _HAVE_RICH else input("  小说名称: ")
    if not title:
        msg("❌ 小说名称不能为空", "red")
        sys.exit(1)

    author = Prompt.ask("  作者名", default="AI创作助手") if _HAVE_RICH else input("  作者名 (默认: AI创作助手): ") or "AI创作助手"
    genre = Prompt.ask("  流派", default="系统流") if _HAVE_RICH else input("  流派 (默认: 系统流): ") or "系统流"
    desc = Prompt.ask("  小说简介") if _HAVE_RICH else input("  小说简介: ") or ""

    # World
    world_name = Prompt.ask("  世界名称", default="玄天大陆") if _HAVE_RICH else input("  世界名称 (默认: 玄天大陆): ") or "玄天大陆"
    world_bg = Prompt.ask("  世界背景", default="一个以修仙为主的大陆") if _HAVE_RICH else input("  世界背景 (默认: 一个以修仙为主的大陆): ") or "一个以修仙为主的大陆"

    # Protagonist
    prot_name = Prompt.ask("  主角姓名", default="林风") if _HAVE_RICH else input("  主角姓名 (默认: 林风): ") or "林风"
    prot_power = Prompt.ask("  初始实力", default="练气") if _HAVE_RICH else input("  初始实力 (默认: 练气): ") or "练气"

    # Generation
    target = int(Prompt.ask("  目标章节数", default="500") if _HAVE_RICH else input("  目标章节数 (默认: 500): ") or "500")
    words = int(Prompt.ask("  每章字数", default="2500") if _HAVE_RICH else input("  每章字数 (默认: 2500): ") or "2500")

    # Build config
    config = AppConfig(
        novel=NovelConfig(
            title=title,
            author=author,
            genre=genre,
            description=desc,
            world={"name": world_name, "background": world_bg},
            protagonist={"name": prot_name, "starting_power": prot_power},
            generation={
                "target_chapters": target,
                "chapter_word_count": words,
                "style": "网文风格 - 节奏明快，每章有爽点",
                "plot_speed": "适中的节奏",
            },
        ),
    )

    # Save config file
    config_path = Path(f"{title}.yaml")
    config_path.write_text(
        f"# {title} - 小说配置\n"
        f"# 由 fanqie-novel new 自动生成\n",
        encoding="utf-8",
    )
    msg(f"\n✅ 小说《{title}》创建完成！", "bold green")
    msg(f"  配置文件: {config_path.resolve()}")
    msg(f"  运行 'fanqie-novel auto --config {config_path.name}' 开始自动生成和发布", "cyan")


def cmd_generate(args: argparse.Namespace) -> None:
    """Generate chapters for a novel."""
    if not args.config:
        msg("❌ 请指定 --config 参数", "red")
        sys.exit(1)

    config = load_config(args.config)
    novels_dir = getattr(args, "novels_dir", NOVELS_DIR)
    state = NovelState.load(novels_dir, _novel_name(config))

    # If first time, initialize from config
    if state.current_chapter == 0:
        state = NovelState.from_config(config)
        state.save(novels_dir)

    memory = NovelMemory(state)
    generator = DeepSeekGenerator(config, state, memory)

    count = args.count or 1
    msg(f"📝 准备生成 {count} 章...", "cyan")

    chapters = generator.generate_chapters(count, novels_dir)

    panel(
        "📊 生成统计",
        f"已生成 {len(chapters)} 章\n"
        f"当前总章节: {state.current_chapter}\n"
        f"当前总字数: {state.total_words:,}",
        "green",
    )


def cmd_publish(args: argparse.Namespace) -> None:
    """Upload chapters to Fanqie Novel."""
    if not args.config:
        msg("❌ 请指定 --config 参数", "red")
        sys.exit(1)

    config = load_config(args.config)
    novels_dir = getattr(args, "novels_dir", NOVELS_DIR)
    state = NovelState.load(novels_dir, _novel_name(config))

    chapters = Chapter.load_latest(novels_dir, _novel_name(config), n=args.count or 5)
    if not chapters:
        msg("⚠️  没有找到已生成的章节，请先运行 fanqie-novel generate", "yellow")
        return

    msg(f"📤 准备上传 {len(chapters)} 个章节...", "cyan")
    publisher = FanqiePublisher(config)
    publisher.publish_all(chapters)
    publisher.close()


def cmd_auto(args: argparse.Namespace) -> None:
    """Full pipeline: generate + publish."""
    if not args.config:
        msg("❌ 请指定 --config 参数", "red")
        sys.exit(1)

    config = load_config(args.config)
    novels_dir = getattr(args, "novels_dir", NOVELS_DIR)
    state = NovelState.load(novels_dir, _novel_name(config))

    if state.current_chapter == 0:
        state = NovelState.from_config(config)
        state.save(novels_dir)

    memory = NovelMemory(state)
    generator = DeepSeekGenerator(config, state, memory)
    count = args.count or 1

    msg(f"\n🚀 开始全自动流程: 生成{count}章 + 上传到番茄小说", "bold cyan")

    # Generate all chapters first
    chapters = generator.generate_chapters(count, novels_dir)

    if chapters:
        msg(f"\n📤 生成完成，开始上传 {len(chapters)} 章到番茄小说...", "bold cyan")
        publisher = FanqiePublisher(config)
        publisher.publish_all(chapters)
        publisher.close()
    else:
        msg("⚠️  没有生成任何章节", "yellow")
        return

    panel(
        "✅ 全自动流程完成",
        f"已生成并上传 {len(chapters)} 章\n"
        f"当前总章节: {state.current_chapter}\n"
        f"当前总字数: {state.total_words:,}",
        "bold green",
    )


def cmd_status(args: argparse.Namespace) -> None:
    """Show current novel status."""
    if not args.config:
        msg("❌ 请指定 --config 参数", "red")
        sys.exit(1)

    config = load_config(args.config)
    novels_dir = getattr(args, "novels_dir", NOVELS_DIR)
    title = _novel_name(config)
    state = NovelState.load(novels_dir, title)

    # Show state info
    if _HAVE_RICH:
        table = Table(title=f"📖 《{title}》状态")
        table.add_column("指标", style="cyan")
        table.add_column("数值", style="white")

        table.add_row("作者", state.author or config.novel.author)
        table.add_row("流派", f"{state.genre or config.novel.genre} / {state.sub_genre or config.novel.sub_genre}")
        table.add_row("已写章节", str(state.current_chapter))
        table.add_row("目标章节", str(config.novel.generation.target_chapters))
        progress_pct = (state.current_chapter / config.novel.generation.target_chapters * 100) if config.novel.generation.target_chapters > 0 else 0
        table.add_row("完成进度", f"{progress_pct:.1f}%")
        table.add_row("总字数", f"{state.total_words:,}")
        table.add_row("主角实力", state.protagonist.power_level or config.novel.protagonist.starting_power)
        table.add_row("主角技能", "、".join(state.protagonist.skills) if state.protagonist.skills else "暂无")
        table.add_row("当前剧情弧", state.current_arc)

        # Skills section
        skill_names = config.novel.generation.skills
        if skill_names:
            try:
                from ..skills.compiler import SkillCompiler
                compiler = SkillCompiler()
                skills_info = compiler.get_loaded_skills_info(skill_names)
                if skills_info:
                    skill_str = "、".join(
                        f"{s['name']} ({s['type']})" for s in skills_info
                    )
                else:
                    skill_str = "、".join(skill_names)
                table.add_row("写作技能", skill_str)
            except Exception:
                table.add_row("写作技能", "、".join(skill_names))

        _console.print(table)

        # Show skill validation hints
        if skill_names:
            try:
                from ..skills.compiler import SkillCompiler
                compiler = SkillCompiler()
                messages = compiler.validate_skills(skill_names)
                for m in messages:
                    msg(m, "dim white")
            except Exception:
                pass
    else:
        print(f"--- 《{title}》状态 ---")
        print(f"作者: {state.author or config.novel.author}")
        print(f"流派: {state.genre or config.novel.genre}")
        print(f"已写章节: {state.current_chapter} / {config.novel.generation.target_chapters}")
        print(f"总字数: {state.total_words:,}")
        print(f"主角实力: {state.protagonist.power_level or config.novel.protagonist.starting_power}")
        print(f"当前剧情弧: {state.current_arc}")
        print("-----------------------")

    # Show recent chapter list
    chapters = Chapter.list_all(novels_dir, title)
    if chapters:
        recent = chapters[-5:]
        msg(f"\n📄 最近{len(recent)}章: {', '.join(f'#{n}' for n in recent)}", "cyan")
    else:
        msg("\n📄 尚无已生成的章节", "yellow")


def cmd_list(args: argparse.Namespace) -> None:
    """List all novels."""
    novels_dir = getattr(args, "novels_dir", NOVELS_DIR)
    novels_path = Path(novels_dir)

    if not novels_path.exists():
        msg("📂 暂无小说", "yellow")
        return

    novels = [d for d in novels_path.iterdir() if d.is_dir()]

    if not novels:
        msg("📂 暂无小说", "yellow")
        return

    if _HAVE_RICH:
        table = Table(title="📚 所有小说")
        table.add_column("名称", style="cyan")
        table.add_column("章节", style="white")
        table.add_column("字数", style="white")
        table.add_column("状态", style="green")

        for novel_dir in novels:
            title = novel_dir.name
            state = NovelState.load(novels_dir, title)
            status = "进行中" if state.current_chapter > 0 else "未开始"
            table.add_row(
                title,
                str(state.current_chapter),
                f"{state.total_words:,}",
                status,
            )
        _console.print(table)
    else:
        print("--- 所有小说 ---")
        for novel_dir in novels:
            title = novel_dir.name
            state = NovelState.load(novels_dir, title)
            print(f"  {title}: {state.current_chapter}章 / {state.total_words:,}字")
        print("----------------")


def cmd_skills(args: argparse.Namespace) -> None:
    """List all available writing skills."""
    try:
        from .skills.loader import SkillLoader
    except ImportError:
        msg("❌ 技能模块不可用", "red")
        return

    loader = SkillLoader("skills")
    available = loader.list_available()

    if not available:
        msg("📂 暂无可用写作技能", "yellow")
        msg("  在 skills/ 目录下添加 YAML 文件即可创建新技能", "dim white")
        return

    if _HAVE_RICH:
        table = Table(title="📝 可用写作技能")
        table.add_column("名称", style="cyan")
        table.add_column("类型", style="magenta")
        table.add_column("描述", style="white")
        table.add_column("文件", style="dim")

        skills_list = loader.load_all()
        for name, skill in sorted(skills_list.items()):
            # Get short path relative to project
            rel_path = skill.file_path.replace(str(Path("skills").resolve()), "skills")
            if len(rel_path) > 30:
                rel_path = "..." + rel_path[-27:]

            type_labels = {
                "style": "风格",
                "structure": "结构",
                "trope": "套路",
                "world": "世界观",
                "character": "人物",
            }
            type_str = type_labels.get(skill.type.value, skill.type.value)

            table.add_row(
                skill.name,
                type_str,
                skill.description[:50] + ("..." if len(skill.description) > 50 else ""),
                rel_path,
            )
        _console.print(table)

        # Usage hint
        msg("\n💡 在 config.yaml 的 generation.skills 中添加技能名称来启用:", "dim white")
        msg("  generation:", "dim white")
        msg("    skills:", "dim white")
        for name in sorted(available.keys())[:5]:
            msg(f"      - {name}", "dim white")
        if len(available) > 5:
            msg(f"      # ... 还有 {len(available) - 5} 个可用技能", "dim white")
    else:
        print("--- 可用写作技能 ---")
        for name, desc in sorted(available.items()):
            print(f"  {name}: {desc}")
        print("-------------------")


def cmd_spider(args: argparse.Namespace) -> None:
    """Crawl a novel from Fanqie as a reference style."""
    try:
        from .spider import FanqieSpider
    except ImportError:
        msg("❌ 爬虫模块不可用", "red")
        return

    if not args.url and not args.search:
        msg("❌ 请指定 --url 或 --search 参数", "red")
        msg("  示例:", "dim white")
        msg("    fanqie-novel spider --url https://fanqienovel.com/page/xxx", "dim white")
        msg("    fanqie-novel spider --search 凡人修仙传 --max 50", "dim white")
        return

    spider = FanqieSpider(headless=args.headless)

    if args.search:
        msg(f"🔍 正在搜索: {args.search}", "bold cyan")
        results = spider.search_novel(args.search)
        if not results:
            msg("❌ 未找到匹配的小说", "red")
            spider.close()
            return

        if _HAVE_RICH:
            from rich.table import Table
            table = Table(title=f"搜索结果: {args.search}")
            table.add_column("#", style="dim")
            table.add_column("书名", style="cyan")
            table.add_column("作者", style="green")
            for i, r in enumerate(results[:10], 1):
                table.add_row(str(i), r.get("title", ""), r.get("author", ""))
            _console.print(table)
        else:
            print("--- 搜索结果 ---")
            for i, r in enumerate(results[:10], 1):
                print(f"  {i}. {r.get('title', '')} - {r.get('author', '')}")
            print("----------------")

        if len(results) > 1:
            choice = Prompt.ask(
                "选择要爬取的小说编号",
                choices=[str(i) for i in range(1, min(len(results), 10) + 1)],
                default="1",
            ) if _HAVE_RICH else input("选择编号 (默认1): ") or "1"
            selected = results[int(choice) - 1]
        else:
            selected = results[0]

        url = selected.get("url", "")
        if not url:
            msg("❌ 未找到小说URL", "red")
            spider.close()
            return

        msg(f"📖 已选择: {selected.get('title', '')}", "bold cyan")
    else:
        url = args.url

    spider.crawl_novel(
        url=url,
        max_chapters=args.max,
        start_from=args.start,
        output_dir=args.output,
    )


# ---------------------------------------------------------------------------
# CLI parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fanqie-novel",
        description="🍅 番茄小说自动创作系统 — Fanqie Novel Auto-Generator",
        epilog="示例: fanqie-novel auto --config my-novel.yaml --count 5",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"fanqie-novel v{__version__}",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # new
    p_new = sub.add_parser("new", help="创建新小说")
    p_new.add_argument("--config", help="配置文件路径（可选，不提供则交互式创建）")

    # generate
    p_gen = sub.add_parser("generate", help="生成章节")
    p_gen.add_argument("--config", required=True, help="配置文件路径")
    p_gen.add_argument("--count", type=int, default=1, help="生成章节数")
    p_gen.add_argument("--novels-dir", default=NOVELS_DIR, help="小说存储目录")

    # publish
    p_pub = sub.add_parser("publish", help="上传到番茄小说")
    p_pub.add_argument("--config", required=True, help="配置文件路径")
    p_pub.add_argument("--count", type=int, default=5, help="上传最近N章")
    p_pub.add_argument("--novels-dir", default=NOVELS_DIR, help="小说存储目录")

    # auto
    p_auto = sub.add_parser("auto", help="全自动: 生成 + 上传")
    p_auto.add_argument("--config", required=True, help="配置文件路径")
    p_auto.add_argument("--count", type=int, default=1, help="生成并上传章节数")
    p_auto.add_argument("--novels-dir", default=NOVELS_DIR, help="小说存储目录")

    # status
    p_st = sub.add_parser("status", help="查看小说状态")
    p_st.add_argument("--config", required=True, help="配置文件路径")
    p_st.add_argument("--novels-dir", default=NOVELS_DIR, help="小说存储目录")

    # list
    sub.add_parser("list", help="列出所有小说")

    # skills
    sub.add_parser("skills", help="列出所有可用写作技能")

    # spider
    p_spider = sub.add_parser("spider", help="爬取番茄小说作为参考风格")
    p_spider.add_argument("--url", help="番茄小说页面URL")
    p_spider.add_argument("--search", help="搜索关键词")
    p_spider.add_argument("--max", type=int, default=0, help="最大抓取章节数 (0=全部)")
    p_spider.add_argument("--start", type=int, default=0, help="起始章节索引")
    p_spider.add_argument("--output", help="输出目录 (默认 skills/references/{title}/)")
    p_spider.add_argument("--headless", action="store_true", default=True,
                         help="无头浏览器模式 (默认开启)")

    return parser


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    cmd_map = {
        "new": cmd_new,
        "generate": cmd_generate,
        "publish": cmd_publish,
        "auto": cmd_auto,
        "status": cmd_status,
        "list": cmd_list,
        "skills": cmd_skills,
        "spider": cmd_spider,
    }

    handler = cmd_map.get(args.command)
    if handler:
        handler(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
