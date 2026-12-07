"""Read public blog bodies before selecting; never access member-only content."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import urlparse
import re
import requests
from bs4 import BeautifulSoup

SPONSOR_TERMS = (
    "협찬", "체험단", "제공받", "제공 받", "원고료", "그래가", "그레가",
    "graega", "파트너스", "제휴 마케팅", "제휴마케팅", "수수료를 제공",
)
# 본문에서 확인되는 영업·매물 글 신호 (검색 발췌에는 안 보이고 본문 끝에 나오는 경우가 많음)
COMMERCIAL_TERMS = (
    "상담 문의", "무료 상담", "견적 문의", "카톡 상담", "카카오톡 상담",
    "오픈채팅", "문의 주시면", "전화 주세요", "매매가", "권리금",
    "가입 상담", "보험 상담", "상담 신청", "도입 문의", "설치 문의",
)
INSIGHT_TERMS = (
    "매너타임", "순찰", "청소", "개별", "온수", "울타리", "동선", "체험",
    "보물찾기", "사탕", "재방문", "응대", "사장님", "매점", "그늘",
    "불편", "단점", "사이트", "수압", "운영시간", "분리수거",
)


def enrich_public_reviews(items, limit=120):
    from ai_filter import _rule_based_score
    blogs = sorted(
        [item for item in items if urlparse(item.url).netloc in ("blog.naver.com", "m.blog.naver.com")],
        key=_rule_based_score, reverse=True,
    )[:limit]
    results = {}
    def read(item):
        try:
            url = item.url.replace("://blog.naver.com/", "://m.blog.naver.com/")
            response = requests.get(url, timeout=12)
            response.raise_for_status()
            body = BeautifulSoup(response.text, "html.parser").select_one(".se-main-container")
            if body is None:
                return item.url, item
            full_text = body.get_text(" ", strip=True).lower()
            if any(term in full_text for term in SPONSOR_TERMS):
                return item.url, None
            if any(term in full_text for term in COMMERCIAL_TERMS):
                return item.url, None
            paragraphs = [" ".join(p.get_text(" ", strip=True).split()) for p in body.select("p")]
            evidence = []
            for paragraph in paragraphs:
                if not 20 <= len(paragraph) <= 220 or paragraph.startswith("#"):
                    continue
                if any(term in paragraph for term in INSIGHT_TERMS) and paragraph not in evidence:
                    evidence.append(paragraph)
                if sum(map(len, evidence)) >= 600:
                    break
            enriched = replace(item)
            if evidence:
                enriched.description = " / ".join(evidence)[:750]
            enriched.evidence_basis = "public_blog_body"
            return item.url, enriched
        except (requests.RequestException, ValueError):
            return item.url, item
    with ThreadPoolExecutor(max_workers=6) as executor:
        for url, item in executor.map(read, blogs):
            results[url] = item
    print(f"Public blog verification: {len(blogs)} checked, {sum(value is None for value in results.values())} sponsored/commercial posts excluded")
    blog_checked = [results.get(item.url, item) for item in items if results.get(item.url, item) is not None]
    return enrich_news_bodies(blog_checked)


NEWS_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_NUMBER = re.compile(r"\d")


def enrich_news_bodies(items, limit=60):
    """네이버 뉴스 본문을 읽어 수치·인용 문장을 description에 넣는다.

    뉴스 API 발췌는 100자 안팎이라 수치가 빠지고, AI 필터가 데일리안형 기사의
    가치를 판단할 근거가 없다. 공개 기사 본문만 읽는다.
    """
    targets = [
        item for item in items
        if "n.news.naver.com" in (getattr(item, "alt_url", "") or item.url)
    ][:limit]
    results = {}

    def read(item):
        url = getattr(item, "alt_url", "") or item.url
        try:
            response = requests.get(url, headers=NEWS_HEADERS, timeout=12)
            response.raise_for_status()
            body = BeautifulSoup(response.text, "html.parser").select_one("#dic_area")
            if body is None:
                return item.url, item
            text = " ".join(body.get_text(" ", strip=True).split())
            sentences = [s.strip() for s in re.split(r"(?<=[.다])\s+", text) if 20 <= len(s.strip()) <= 220]
            # 수치가 있는 문장과 인용(현장 목소리)을 우선 배치
            key = [s for s in sentences if _NUMBER.search(s) or "“" in s or '"' in s]
            rest = [s for s in sentences if s not in key]
            evidence = []
            for sentence in key + rest:
                if sum(map(len, evidence)) >= 650:
                    break
                evidence.append(sentence)
            enriched = replace(item)
            if evidence:
                enriched.description = " ".join(evidence)[:700]
                enriched.evidence_basis = "public_news_body"
            return item.url, enriched
        except (requests.RequestException, ValueError):
            return item.url, item

    with ThreadPoolExecutor(max_workers=6) as executor:
        for url, item in executor.map(read, targets):
            results[url] = item
    print(f"News body enrichment: {sum(1 for v in results.values() if v.evidence_basis == 'public_news_body')}/{len(targets)} articles")
    return [results.get(item.url, item) for item in items]
