"""Novel state manager — tracks protagonist, plot arcs, world events, and continuity.

This is the brain of the novel agent. It maintains:

- Chapter progress (which chapter we're on)
- Protagonist state (power level, skills, items, relationships)
- Plot arc tracking (current arc type, progress within arc)
- World events log (important world-changing events)
- Character registry (supporting characters with roles)
- Context generation for LLM prompts

All data is saved/loaded from ``novels/{title}/metadata.json``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import AppConfig


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class CharacterState:
    """State of a single character (protagonist or supporting)."""

    name: str
    role: str  # "protagonist", "love_interest", "ally", "rival", "villain"
    power_level: str = ""  # current cultivation realm / power level
    skills: List[str] = field(default_factory=list)
    items: List[str] = field(default_factory=list)
    description: str = ""  # last-known description
    relationship_with_mc: str = ""  # 与主角的关系
    last_appearance: int = 0  # chapter number last seen in


@dataclass
class WorldEvent:
    """A significant event that happened in the story world."""

    chapter: int
    event_type: str  # "battle", "discovery", "revelation", "realm_break", "meeting", etc.
    description: str
    affected_characters: List[str] = field(default_factory=list)
    permanent_change: bool = False  # does this event permanently change the world?


@dataclass
class PlotArc:
    """A story arc with its progression state."""

    name: str
    arc_type: str  # "introduction", "rising", "climax", "falling", "resolution", "new_world"
    start_chapter: int
    end_chapter: int = 0  # 0 means ongoing
    description: str = ""
    progress: float = 0.0  # 0.0 to 1.0
    is_complete: bool = False


@dataclass
class NovelState:
    """Complete state snapshot for a novel.

    Saved to ``novels/{title}/metadata.json``.
    """

    novel_title: str
    author: str = ""
    genre: str = ""
    sub_genre: str = ""

    # Chapter tracking
    current_chapter: int = 0
    total_words: int = 0

    # Protagonist
    protagonist: CharacterState = field(default_factory=lambda: CharacterState(name="", role="protagonist"))

    # Supporting characters
    supporting_characters: Dict[str, CharacterState] = field(default_factory=dict)

    # Plot arcs
    current_arc: str = "introduction"
    arcs: Dict[str, PlotArc] = field(default_factory=dict)

    # World events (most recent first)
    world_events: List[WorldEvent] = field(default_factory=list)
    MAX_EVENTS: int = 50

    # Summary accumulation
    chapter_summaries: Dict[int, str] = field(default_factory=dict)

    # Last updated
    updated_at: str = ""

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "novel_title": self.novel_title,
            "author": self.author,
            "genre": self.genre,
            "sub_genre": self.sub_genre,
            "current_chapter": self.current_chapter,
            "total_words": self.total_words,
            "protagonist": asdict(self.protagonist),
            "supporting_characters": {
                k: asdict(v) for k, v in self.supporting_characters.items()
            },
            "current_arc": self.current_arc,
            "arcs": {k: asdict(v) for k, v in self.arcs.items()},
            "world_events": [asdict(e) for e in self.world_events],
            "chapter_summaries": {
                str(k): v for k, v in self.chapter_summaries.items()
            },
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "NovelState":
        """Reconstruct from a dict (loaded from JSON)."""
        # Reconstruct nested objects
        prot_data = data.get("protagonist", {})
        protagonist = CharacterState(**prot_data) if prot_data else CharacterState(name="", role="protagonist")

        supporting = {}
        for name, ch_data in data.get("supporting_characters", {}).items():
            supporting[name] = CharacterState(**ch_data)

        arcs = {}
        for name, arc_data in data.get("arcs", {}).items():
            arcs[name] = PlotArc(**arc_data)

        events = [WorldEvent(**e) for e in data.get("world_events", [])]

        summaries = {int(k): v for k, v in data.get("chapter_summaries", {}).items()}

        return cls(
            novel_title=data.get("novel_title", ""),
            author=data.get("author", ""),
            genre=data.get("genre", ""),
            sub_genre=data.get("sub_genre", ""),
            current_chapter=data.get("current_chapter", 0),
            total_words=data.get("total_words", 0),
            protagonist=protagonist,
            supporting_characters=supporting,
            current_arc=data.get("current_arc", "introduction"),
            arcs=arcs,
            world_events=events,
            chapter_summaries=summaries,
            updated_at=data.get("updated_at", ""),
        )

    # ------------------------------------------------------------------
    # File I/O
    # ------------------------------------------------------------------

    @staticmethod
    def _metadata_path(novels_dir: str, title: str) -> Path:
        return Path(novels_dir) / title / "metadata.json"

    def save(self, novels_dir: str = "novels") -> Path:
        """Persist the current state to disk."""
        self.updated_at = datetime.now().isoformat()
        dst = self._metadata_path(novels_dir, self.novel_title)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return dst.resolve()

    @classmethod
    def load(cls, novels_dir: str, title: str) -> "NovelState":
        """Load state from disk, or return a fresh empty state if not found."""
        src = cls._metadata_path(novels_dir, title)
        if not src.exists():
            return cls(novel_title=title)
        data = json.loads(src.read_text(encoding="utf-8"))
        return cls.from_dict(data)

    # ------------------------------------------------------------------
    # State mutation helpers
    # ------------------------------------------------------------------

    def advance_chapter(self, chapter_number: int, word_count: int) -> None:
        """Advance to the next chapter, update counters."""
        self.current_chapter = chapter_number
        self.total_words += word_count

    def set_protagonist_skill(self, skill: str) -> None:
        if skill not in self.protagonist.skills:
            self.protagonist.skills.append(skill)

    def set_protagonist_item(self, item: str) -> None:
        if item not in self.protagonist.items:
            self.protagonist.items.append(item)

    def update_protagonist_power(self, new_level: str) -> None:
        """Update protagonist's power level (realm breakthrough etc.)."""
        self.protagonist.power_level = new_level

    def register_character(self, character: CharacterState) -> None:
        """Add or update a supporting character."""
        self.supporting_characters[character.name] = character

    def add_world_event(self, event: WorldEvent) -> None:
        """Record a world event (keeps the list bounded)."""
        self.world_events.insert(0, event)
        if len(self.world_events) > self.MAX_EVENTS:
            self.world_events = self.world_events[: self.MAX_EVENTS]

    def add_summary(self, chapter_number: int, summary: str) -> None:
        """Store a chapter summary for memory/context."""
        self.chapter_summaries[chapter_number] = summary

    def start_arc(self, name: str, arc_type: str, description: str = "") -> None:
        """Begin a new plot arc."""
        self.arcs[name] = PlotArc(
            name=name,
            arc_type=arc_type,
            start_chapter=self.current_chapter + 1,
            description=description,
            progress=0.0,
            is_complete=False,
        )
        self.current_arc = name

    def complete_arc(self, name: str) -> None:
        """Mark an arc as complete."""
        if name in self.arcs:
            self.arcs[name].end_chapter = self.current_chapter
            self.arcs[name].progress = 1.0
            self.arcs[name].is_complete = True

    # ------------------------------------------------------------------
    # Context generation for LLM
    # ------------------------------------------------------------------

    def get_context_prompt(self, config: AppConfig, recent_chapters: list) -> str:
        """Build a comprehensive context prompt for the LLM.

        This is the core continuity mechanism — it tells the LLM everything
        that has happened so far, what state the world is in, and what the
        next chapter should cover.

        Args:
            config: The full AppConfig (for world settings, style, etc.)
            recent_chapters: List of recent Chapter objects (full text).

        Returns:
            A Chinese-language context prompt string.
        """
        parts: list[str] = []

        # -- Novel info --
        parts.append(f"【小说信息】")
        parts.append(f"书名：{self.novel_title}")
        parts.append(f"作者：{self.author}")
        parts.append(f"流派：{self.genre} / {self.sub_genre}")
        parts.append(f"简介：{config.novel.description}")
        parts.append("")

        # -- World setting --
        parts.append(f"【世界观设定】")
        parts.append(f"世界名称：{config.novel.world.name}")
        parts.append(f"世界背景：{config.novel.world.background}")
        if config.novel.world.power_system.levels:
            levels_str = " > ".join(config.novel.world.power_system.levels)
            parts.append(f"力量体系（{config.novel.world.power_system.name}）：{levels_str}")
        parts.append("")

        # -- Protagonist --
        parts.append(f"【主角状态】")
        p = self.protagonist
        parts.append(f"姓名：{p.name}")
        parts.append(f"当前实力：{p.power_level or config.novel.protagonist.starting_power}")
        if p.skills:
            parts.append(f"已习得技能：{'、'.join(p.skills)}")
        if p.items:
            parts.append(f"持有物品：{'、'.join(p.items)}")
        parts.append(f"性格：{config.novel.protagonist.personality}")
        parts.append("")

        # -- System (if applicable) --
        if config.novel.system:
            parts.append(f"【系统设定】")
            parts.append(f"系统名称：{config.novel.system.name}")
            parts.append(f"属性类型：{'、'.join(config.novel.system.stat_types)}")
            parts.append(f"稀有度等级：{' > '.join(config.novel.system.rarity_levels)}")
            parts.append("")

        # -- Supporting characters --
        if self.supporting_characters:
            parts.append(f"【配角状态】")
            for ch in self.supporting_characters.values():
                parts.append(f"- {ch.name}（{ch.role}）：{ch.description}")
                if ch.power_level:
                    parts.append(f"  实力：{ch.power_level}")
                if ch.relationship_with_mc:
                    parts.append(f"  与主角关系：{ch.relationship_with_mc}")
            parts.append("")

        # -- Current plot arc --
        parts.append(f"【当前剧情弧】")
        if self.current_arc in self.arcs:
            arc = self.arcs[self.current_arc]
            parts.append(f"名称：{arc.name}")
            parts.append(f"类型：{arc.arc_type}")
            parts.append(f"描述：{arc.description}")
            parts.append(f"进度：{arc.progress:.0%}")
        parts.append("")

        # -- Recent world events --
        if self.world_events:
            parts.append(f"【近期重要事件】")
            for evt in self.world_events[:10]:
                marker = "★" if evt.permanent_change else "·"
                parts.append(f"{marker} 第{evt.chapter}章 - {evt.description}")
                if evt.affected_characters:
                    parts.append(f"  涉及人物：{'、'.join(evt.affected_characters)}")
            parts.append("")

        # -- Recent chapter summaries --
        if self.chapter_summaries:
            # Show last 15 summaries
            recent_nums = sorted(self.chapter_summaries.keys())[-15:]
            parts.append(f"【前情提要（最近{len(recent_nums)}章）】")
            for num in recent_nums:
                parts.append(f"第{num}章：{self.chapter_summaries[num]}")
            parts.append("")

        # -- Recent chapter full text (sliding window) --
        if recent_chapters:
            parts.append(f"【最近章节全文参考（最近{len(recent_chapters)}章）】")
            for ch in recent_chapters:
                parts.append(f"=== 第{ch.chapter_number}章 {ch.title} ===")
                parts.append(ch.content[:1500])  # Trim to avoid token overflow
                parts.append("")
            parts.append("")

        # -- Generation instruction --
        parts.append(f"【生成指令】")
        next_ch = self.current_chapter + 1
        parts.append(f"当前已写至第{self.current_chapter}章，目标总章节数：{config.novel.generation.target_chapters}章")
        parts.append(f"每章目标字数：{config.novel.generation.chapter_word_count}字左右")

        # Add specific plot direction based on what chapter we're writing
        plot_direction = ""
        next_ch = self.current_chapter + 1

        # ---- 前14章剧情指引 ----
        # 严格模仿《无所谓系统会出手》的写作节奏：
        # - 不说规则不说副本，直接演。死人就是死人，没有解说。
        # - 系统不解释功能，主角自己试。系统之间性格各异。
        # - 旁白痞里痞气，像在跟兄弟吹牛。短句。全程吐槽。
        # - 每章前500字必出事。每章结尾留钩子。
        # - 每1-2章换一个新系统（或至少试一个新系统盒子）。
        # - 死在探索里，不是死在剧情杀里。主角每次死都有信息增量。
        #
        # 【第1-14章主线：幸福旅馆】
        # 旅馆本身就是陷阱——老板娘是院长的人，老板娘的能力是气味追踪。
        # 三楼杂物间藏着前穿越者留下的系统盒子堆。
        # 主角目标是：活着走出旅馆，带走至少一个能用的系统。

        plot_map = {
            1: '陈平安在旅馆床上惊醒。脑子里一个声音说：你刚才死了一次，读档次数剩6。楼下传来一声闷响——像是什么重物砸在地上。他趴在窗户上往下看：楼下一个男人仰面躺着，脖子扭成了不可能的角度，死了。暗红色的血从耳朵里流出来。街对面站着一个女人，正抬头看着他笑。他认出了那张脸——是旅馆的老板娘。',
            2: '陈平安拉上窗帘，心跳快得不行。老板娘杀人了。他得跑。开门——走廊里站着一个穿白色背心的男人，靠在墙上看他："去哪儿？"陈平安说下楼买水。白背心笑了笑："楼下关门了。"陈平安退回房间，锁上门。他搜了一遍房间——床底下塞着一个旅行袋，拉开拉链，里面全是巴掌大的金属盒子。五六个。每个盒子上都刻着编号：LS-03-DQXS、DS-07-GYFZ、LX-02-MXJT、DS-04-FKHS、LS-06-LBCS。盒子里没有任何说明。他还没反应过来，房门被一脚踢开了。老板娘站在门口，手里攥着一把带血的钥匙。',
            3: '陈平安抱着旅行袋从二楼窗户跳了出去。右腿一阵剧痛——崴了。他一瘸一拐跑进对面的巷子，躲在一个垃圾桶后面。翻了翻旅行袋，随手拿了一个盒子——DS-07-GYFZ。打开。什么都没有发生。几秒后右手开始发痒，掌心浮现出一个数字：5。他正想这是什么意思，老板娘的身影出现在巷口。她没看他，但鼻子在抽动——像狗一样在闻空气。陈平安捂住嘴，心里一沉：她能闻到我在哪。掌心的数字：4。',
            4: '陈平安拼命跑。掌心的数字在跳：4到3再到4。稍微冷静了一点——这数字可能代表什么。跑出两个街区后，数字变成2。又跑一百米，变1。停下来。数字变0。老板娘没有追来。他瘫坐在地上，盯着掌心的数字。存档系统突然插话：【DS-07-GYFZ，残损61%。推测功能：危险距离感知——数字越大危险越近】陈平安说："你能说话了？"【我一直能。只是不想说】【你现在能动脑子了，我愿意多说两句】',
            5: '陈平安找了家早餐店吃了碗面，翻出旅行袋，把剩下的盒子全倒出来。LS-03-DQXS、LX-02-MXJT、DS-04-FKHS、LS-06-LBCS，加上床底下还有一个没编号的。一共六个。他掏出DS-04-FKHS打开。一股电流感窜进手臂，左手指甲变成了黑色。他用黑指甲敲了一下桌子——桌面裂开了一条缝。又敲了一下——整张桌子塌了。早餐店老板冲过来。陈平安扔下钱就跑。边跑边看着自己的黑指甲：这他妈是指甲刀？还是说只要是我手指甲碰到的都会碎？',
            6: '陈平安躲进一个废弃公交站台，摊开六个盒子。DS-07-GYFZ（危险感知，已激活）、DS-04-FKHS（碎甲，已激活），还有四个没开。他拿起床底下那个没编号的盒子——上面刻着一个圆圈里面画着一个存档图标。试着打开——打不开。系统弹出一行字：【权限不足。需要收集至少3个系统碎片才能解锁】陈平安："你还会锁自己？"【我是残损的】【残损系统的功能不是全开的】【有碎片才能修复——不然你以为我要这么多盒子干什么】陈平安看了看手里的六个盒子：所以我不是在收集系统——我是在给自己找零件？',
            7: '陈平安决定回旅馆。不是因为勇敢——是因为LS-03-DQXS在靠近旅馆的方向时表面会发热。他猜这个盒子的激活条件跟旅馆有关。翻墙绕到后面，从三楼窗户爬进去。三楼是杂物间，堆满了旧家具和纸箱。LS-03-DQXS热得发烫。打开盒子——一道荧光钻进他的眼睛。他眼前闪过一个画面：一个和他差不多大的男人坐在这个杂物间里，浑身是血，地上扔满了空盒子。那个男人抬头看向他——就像隔着时间在对视——然后笑了："第八个了。前面七个都死了。你也会死。但这个系统——会让你死得明白一点。"画面结束。陈平安发现自己能闻到三楼所有的味道。地板下面有很淡的血腥味。撬开一块松动的木板——下面放着一把钥匙和一张纸条。纸条上写着："老板娘的地下室钥匙。别开那扇门。上一个没死的人留"',
            8: '陈平安拿了钥匙，回到烂尾楼。把六个盒子摆在面前。DS-07-GYFZ（危险感知✓）、DS-04-FKHS（碎甲✓）、LS-03-DQXS（刚激活，似乎是回溯画面+强化嗅觉？）、LX-02-MXJT（未开）、LS-06-LBCS（未开），还有一个没编号的需要3个碎片才能开。他打开了LX-02-MXJT和LS-06-LBCS。LX-02-MXJT激活后，瞳孔变成竖瞳——视野里能看到空气中弥漫的细微气味分子轨迹。存档系统说：【功能不同。一个是嗅觉强化，一个是气味追踪。一个雷达一个导航。】LS-06-LBCS激活后什么都没发生。"这个坏的？"【盒子空了——可能是一次性的，或者需要触发条件】陈平安把六个系统理了一遍。三个能用的：危险感知、碎甲、气味追踪。一个要等触发。一个要修。一个疑似是回溯。能打的牌不多。但够用了。',
            9: '陈平安开始策划。老板娘的能力是气味追踪——但她可能不知道陈平安也有气味追踪系统。用LX-02-MXJT的竖瞳扫描旅馆周围的空气轨迹，得出规律：老板娘每天早上七点出门买菜，九点回来。下午三点到四点会去地下室待一小时。晚上十点后在走廊巡视。"地下室一小时，那就是我的窗口。"下午三点，陈平安翻进旅馆。用DS-07-GYFZ确认老板娘在地下室——数字显示3。他放轻脚步走到地下室门口。钥匙插进去，转动。门开了。',
            10: '地下室不大，墙角一个铁笼子，里面铺着脏被子。旁边有一张桌子，桌上摊着一本翻到一半的笔记本。陈平安翻开，看到密密麻麻的记录——"第12号穿越者。DS系。存活9天。南姐收。""第13号穿越者。LS系。存活6天。林院长收。""第15号穿越者。LX系。存活2天。逃跑。已标记。""第16号穿越者。正在观察。"最后一页写着他的名字——"第17号穿越者。陈平安。系别：DS-01-DSR。状态：在读。"下面还有一行备注："此人从院长处逃脱，潜力评估B+，建议活捉。"陈平安盯着自己的名字看了十几秒。头顶传来脚步声。老板娘回来了。',
            11: '陈平安躲在楼梯底下，捂住口鼻。脚步声到了地下室门口，停住了。钥匙插进锁孔的声音。然后——门没有开。老板娘在门外说："我知道你在下面。"陈平安心跳到了嗓子眼。"你拿了钥匙，进来了。你用了三楼的系统。你觉得你变强了。"老板娘的声音很平静。"但你有没有想过——你打开的每一个系统盒子，都会在我这里留下记录？"陈平安脑子嗡的一声。掌心DS-07-GYFZ显示数字7。老板娘就在门外，距离不到两米。但下一秒，他听到了第三个人的声音——一个男人从远处传来："老板娘，院长让我来提货。"老板娘的声音变了："提什么货？""地下室那个。17号。"陈平安愣住了。院长的人在帮我？',
            12: '门外一阵骚动。老板娘和那个男人吵起来了。陈平安趁这个机会砸开地下室的气窗钻了出去。后巷里，一个穿皮夹克的年轻人站在巷口，手里夹着一根没点燃的烟。年轻人看着他："你是17号？"陈平安没说话。年轻人笑了一下："别紧张。我不是来抓你的。我是来给你带句话的——"他弹了弹烟灰："东区老孙说，如果你能活着走出北区，他那边有个活儿给你干。"陈平安问老孙是谁。年轻人说："和你一样——穿越者。只不过他活了够久，已经不需要跑了。"说完他转身就走了。陈平安站在原地，手里攥着那本笔记本的照片。',
            13: '陈平安回到烂尾楼。整理信息：老板娘叫何芳，能力是气味追踪，是院长的人。院长林远山，能力是记忆读取/篡改，管理整个北区，医院是他的大本营。东区有个叫老孙的穿越者活了很久，在招人。他手里现在有六个系统盒子（三个已激活，一个待激活，一个需要碎片，一个空的）。读档次数剩6。窗外夜幕降临，街上的基因检测犬开始巡逻。他不能永远躲在这里。他需要选一条路：冲出北区投靠老孙，或者潜入医院偷回自己的档案，或者——找到更多系统碎片修复存档系统。他选了第三条。系统弹了一句话：【建议你选第三条。我完整了，你才有可能活着离开这个城市。】【——你忠实的存档系统】',
            14: '陈平安在烂尾楼里过了一夜。天蒙蒙亮的时候，他做出了决定：先修存档系统。碎片怎么找？系统回答他：【你手里的盒子里有碎片。拆一个没用的，给我装上。】陈平安看了看四个还没开的盒子——LX-02-MXJT开了、LS-06-LBCS是空的。还剩两个没编号以外的盒子可以用。他挑了一个最小的——LX-04-TSJ没有其他线索了——打开。里面是一小块发光的晶体，大约指甲盖大小。他拿起来放到没编号的盒子上。晶体融了进去。没编号的盒子震动了一下，表面浮现出一行字：【碎片1/3收集完成。解锁功能：存档点自主设置。你可以在任何地方设置存档，不再局限于死亡位置。】陈平安看着那行字，心里只有一个想法——"操，这个功能早点解锁我第一条命就不用死了。"【你第一条命死得太快，我来不及告诉你。】【而且你也没问。】陈平安把剩下几个盒子收进旅行袋。肚子饿了，他得出去找吃的。刚走到烂尾楼门口，就看到一个穿着白大褂的身影站在对面的路灯下。不是老板娘。是医院的人。那人看着陈平安，举起手里的对讲机，说了一句话。陈平安没听到他说了什么——但他看到三条街之外，同时有三条基因检测犬转向了他这个方向。读档次数：6。他跑。',
        }

        plot_direction = plot_map.get(next_ch, f"承接前文，继续推进剧情。主角在第{next_ch}章中要面对新的挑战或怪谈，并解锁新的信息。")
        plot_direction = plot_map.get(next_ch, f"承接前文，继续推进剧情。主角在第{next_ch}章中要面对新的挑战或怪谈，并解锁新的信息。")

        parts.append(f"剧情指引：{plot_direction}")
        parts.append("")
        parts.append(
            f"请写第{next_ch}章。注意：\n"
            f"1. 严格按照剧情指引走，不要偏离到其他方向\n"
            f"2. 每章必须有死人/战斗/危机——不死人这章就白写\n"
            f"3. 节奏快，短句多，口语化，吐槽不断\n"
            f"4. 字数控制在2000-3000字\n"
            f"5. 用简体中文输出\n"
            f"6. 系统提示精简有个性"
        )

        return "\n".join(parts)

    def _auto_update_from_chapter(
        self, chapter_number: int, content: str, summary: str
    ) -> None:
        """Auto-update state based on chapter content.

        This is called after each chapter is generated. It:
        - Stores the summary
        - Updates the chapter counter
        - (Future: could use LLM to extract power changes, new characters, etc.)
        """
        self.add_summary(chapter_number, summary)
        self.advance_chapter(chapter_number, len(content))

    @classmethod
    def from_config(cls, config: AppConfig) -> "NovelState":
        """Create initial novel state from a AppConfig.

        This is called when starting a brand new novel.
        """
        n = config.novel
        prot = CharacterState(
            name=n.protagonist.name,
            role="protagonist",
            power_level=n.protagonist.starting_power,
            skills=[n.protagonist.starter_skill] if n.protagonist.starter_skill else [],
            description=f"性格：{n.protagonist.personality}。背景：{n.protagonist.background}",
        )

        # Create initial plot arc
        intro_arc = PlotArc(
            name="开篇-引入",
            arc_type="introduction",
            start_chapter=1,
            description=f"主角{n.protagonist.name}进入{n.world.name}世界，初步探索和成长",
            progress=0.0,
            is_complete=False,
        )

        return cls(
            novel_title=n.title,
            author=n.author,
            genre=n.genre,
            sub_genre=n.sub_genre,
            current_chapter=0,
            total_words=0,
            protagonist=prot,
            current_arc="开篇-引入",
            arcs={"开篇-引入": intro_arc},
        )
