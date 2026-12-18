"""Macro domain taxonomy, feed category mapping, and depth priority rules for 5-pillar Daily Briefing."""

from typing import Dict, Tuple

MACRO_DOMAINS: Tuple[str, ...] = ("时政宏观", "AI工程科技", "商业战略", "科学心理", "人文历史艺术")
DEEP_DOMAINS = frozenset({"商业战略", "科学心理", "人文历史艺术"})
DEEP_WINDOW_HOURS = 360  # 15 days for low-frequency longform journals
BUCKET_PROMPT_QUOTA = 8

# High-volume news / gadget feeds capped lower inside domain buckets so longform sources surface.
DEPRIORITIZED_HIGH_FREQ_FEEDS = frozenset(
    {"The Verge", "BBC News - World", "The Guardian World", "NPR News", "EE Times", "Hackaday"}
)

_EXACT_CATEGORY_DOMAIN: Dict[str, str] = {
    "时政宏观": "时政宏观",
    "学术公共": "时政宏观",
    "宏观经济": "时政宏观",
    "国际评论": "时政宏观",
    "公共新闻": "时政宏观",
    "国际新闻": "时政宏观",
    "地缘政治": "时政宏观",
    "外交战略": "时政宏观",
    "公共政策": "时政宏观",
    "AI工程科技": "AI工程科技",
    "科技前沿": "AI工程科技",
    "效率科技": "AI工程科技",
    "技术随笔": "AI工程科技",
    "AI前沿": "AI工程科技",
    "AI工程": "AI工程科技",
    "AI研究": "AI工程科技",
    "芯片半导体": "AI工程科技",
    "硬件工程": "AI工程科技",
    "科技消费": "AI工程科技",
    "商业战略": "商业战略",
    "财经商业": "商业战略",
    "产业经济": "商业战略",
    "商业史": "商业战略",
    "科学心理": "科学心理",
    "基础科学": "科学心理",
    "认知社科": "科学心理",
    "思维决策": "科学心理",
    "心理学": "科学心理",
    "脑科学": "科学心理",
    "神经科学": "科学心理",
    "生命科学": "科学心理",
    "心理学与脑科学": "科学心理",
    "人文历史艺术": "人文历史艺术",
    "思想前沿": "人文历史艺术",
    "人文社科": "人文历史艺术",
    "思想人文": "人文历史艺术",
    "当代艺术": "人文历史艺术",
    "视觉设计": "人文历史艺术",
    "历史文化": "人文历史艺术",
    "文学批评": "人文历史艺术",
}


def resolve_feed_domain(category: str, pool: str = "interest") -> str:
    """Map an arbitrary feed category string onto one of the 5 macro briefing domains."""
    cat = (category or "").strip()
    if cat in _EXACT_CATEGORY_DOMAIN:
        return _EXACT_CATEGORY_DOMAIN[cat]
    if any(k in cat for k in ("心理", "脑", "神经", "科学", "生物", "认知", "思维")):
        return "科学心理"
    if any(k in cat for k in ("商", "战略", "经", "财", "产业", "管理", "金融")):
        return "商业战略"
    if any(k in cat for k in ("文", "史", "哲", "艺", "设计", "思想", "社科")):
        return "人文历史艺术"
    if any(k in cat for k in ("AI", "人工智能", "技术", "工程", "芯片", "硬件", "软件", "科技")):
        return "AI工程科技"
    if any(k in cat for k in ("政", "新闻", "国际", "外交", "地缘", "公共")):
        return "时政宏观"
    return "时政宏观" if pool == "public" else "AI工程科技"
