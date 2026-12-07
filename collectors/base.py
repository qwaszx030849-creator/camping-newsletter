"""
Base collector class for content collection
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional
import logging
import html

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@dataclass
class ContentItem:
    """Represents a single piece of collected content"""
    title: str
    url: str
    source: str
    description: str = ""
    summary: str = ""  # AI-generated summary
    published_date: Optional[datetime] = None
    category: str = ""
    score: float = 0.0  # AI relevance score
    evidence_basis: str = "search_excerpt"
    insight: dict = field(default_factory=dict)
    # 본문 수집용 보조 URL (예: 네이버 뉴스 n.news.naver.com 링크). url에는 언론사 원문 링크를 둠.
    alt_url: str = ""

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "url": self.url,
            "source": self.source,
            "description": self.description,
            "summary": self.summary,
            "published_date": self.published_date.isoformat() if self.published_date else None,
            "category": self.category,
            "score": self.score,
            "evidence_basis": self.evidence_basis,
            "insight": self.insight,
        }


class BaseCollector:
    """Base class for all content collectors"""
    
    def __init__(self, name: str):
        self.name = name
        self.logger = logging.getLogger(f"collector.{name}")
    
    def collect(self, keywords: List[str]) -> List[ContentItem]:
        """Collect content based on keywords. Override in subclasses."""
        raise NotImplementedError("Subclasses must implement collect()")
    
    def _clean_text(self, text: str) -> str:
        """Clean HTML tags and extra whitespace from text"""
        import re
        # Remove HTML tags
        clean = re.sub(r'<[^>]+>', '', text)
        # Naver search responses can contain entities in titles and snippets.
        clean = html.unescape(clean)
        # Remove extra whitespace
        clean = ' '.join(clean.split())
        return clean.strip()
