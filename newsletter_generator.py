"""
Newsletter Generator
선별된 콘텐츠로 뉴스레터를 생성합니다.
"""
from datetime import datetime, timedelta, timezone
from typing import List
import os
import json
import re
from collectors.base import ContentItem
from config import NEWSLETTER_TITLE_PREFIX, OUTPUT_DIR, ARCHIVE_DIR

# Dashboard data directories
DASHBOARD_DIR = os.path.join(os.path.dirname(__file__), "dashboard")
DASHBOARD_ARCHIVE_DIR = os.path.join(DASHBOARD_DIR, "data", "archive")
DASHBOARD_PUBLIC_DATA_DIR = os.path.join(DASHBOARD_DIR, "public", "data")


def get_week_info(date: datetime = None) -> dict:
    """Get year, month, and week number for the given date"""
    if date is None:
        date = datetime.now(timezone(timedelta(hours=9)))
    
    # ISO week number
    year = date.year
    month = date.month
    week = date.isocalendar()[1]
    
    # Calculate week of month (approximate)
    first_day = datetime(year, month, 1)
    week_of_month = ((date.day - 1) // 7) + 1
    
    return {
        "year": year,
        "month": month,
        "week": week,
        "week_of_month": week_of_month,
        "date": date.strftime("%Y-%m-%d"),
        "display": f"{year}년 {month}월 {week_of_month}주차"
    }


def compact_reference(item: ContentItem, limit: int = 140) -> str:
    """Return one concise, article-specific reference point for the issue."""
    insight = item.insight if isinstance(item.insight, dict) else {}
    candidates = [
        insight.get("lesson"),
        insight.get("strength"),
        item.summary,
        item.description,
    ]
    labels = re.compile(
        r"(?:확인된 자료 발췌|운영 적용 제안|확인된 강점|운영자가 배울 점|"
        r"적용 전 확인|캠퍼 반응)\s*:\s*"
    )
    for value in candidates:
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        text = labels.sub(" ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        sentences = re.split(r"(?<=[.!?。！？])\s+", text)
        text = " ".join(sentences[:2]).strip()
        if len(text) > limit:
            text = text[:limit].rsplit(" ", 1)[0].rstrip(".,;: ") + "…"
        return text
    return ""


def generate_newsletter_text(items: List[ContentItem], week_info: dict = None) -> str:
    """
    Generate newsletter text content for KakaoTalk
    카카오톡에서 예쁘게 보이는 포맷
    
    Args:
        items: List of filtered ContentItem objects
        week_info: Week information dictionary
        
    Returns:
        Formatted newsletter text
    """
    if week_info is None:
        week_info = get_week_info()
    
    # 카카오톡 스타일 헤더 (호환성 높은 포맷)
    lines = [
        f"🏕️ 캠핑장 운영 인사이트 노트",
        f"📅 {week_info['display']}",
        "",
        "주변 캠핑장의 운영 방식과 이용자 후기에서 뽑은 벤치마킹 메모입니다.",
        "오래 운영한 캠지기도 내 현장에 적용할 힌트만 빠르게 볼 수 있게 정리했습니다.",
        "",
        "ㅡㅡㅡㅡㅡㅡㅡㅡㅡㅡㅡㅡ",
        "",
    ]
    
    # 콘텐츠 아이템
    for i, item in enumerate(items, 1):
        lines.append(f"📌 {i}. {item.title}")
        lines.append("")

        reference = compact_reference(item)
        if reference:
            lines.append(f"💡 참고할 부분: {reference}")
            lines.append("")

        lines.append(f"🔗 {item.url}")
        lines.append("")
        lines.append("ㅡㅡㅡㅡㅡㅡㅡㅡㅡㅡㅡㅡ")
        lines.append("")
    
    # 푸터
    lines.extend([
        "",
        "📊 지난 인사이트 노트 보기",
        "👉 camping-newsletter.vercel.app",
        "",
        "💡 매주 월요일 발송"
    ])
    
    return "\n".join(lines)


def generate_newsletter_json(
    items: List[ContentItem],
    week_info: dict = None,
    review_candidates: List[ContentItem] = None,
) -> dict:
    """
    Generate newsletter as JSON for dashboard storage
    
    Args:
        items: List of filtered ContentItem objects
        week_info: Week information dictionary
        
    Returns:
        Newsletter data as dictionary
    """
    if week_info is None:
        week_info = get_week_info()
    
    from ai_filter import GENERATION_STATUS
    from editorial_policy import (
        TARGET_ITEMS, TARGET_CANDIDATES, is_recent_article, article_cutoff,
        fallback_insight, normalize_insight,
    )
    for item in list(items) + list(review_candidates or []):
        normalized = normalize_insight(item.insight)
        item.insight = (
            normalized
            if normalized.get("tags") and normalized.get("lesson")
            else fallback_insight(item)
        )
    issue_date = datetime.strptime(week_info["date"], "%Y-%m-%d")
    invalid_dates = [
        item.title for item in list(items) + list(review_candidates or [])
        if not is_recent_article(item, issue_date)
    ]
    if invalid_dates:
        raise ValueError(
            f"Newsletter contains undated or older-than-3-month content: {invalid_dates[:3]}"
        )
    return {
        "quality": {
            "editorial_version": 10,
            "target_items": TARGET_ITEMS,
            "target_candidates": TARGET_CANDIDATES,
            "items_shortfall": max(0, TARGET_ITEMS - len(items)),
            "candidates_shortfall": max(0, TARGET_CANDIDATES - len(review_candidates or [])),
            "summary_generation": dict(GENERATION_STATUS),
            "article_date_policy": {
                "max_age_months": 3,
                "undated_excluded": True,
                "cutoff": article_cutoff(issue_date).isoformat(),
            },
        },
        "id": f"{week_info['year']}-{week_info['month']:02d}-week{week_info['week_of_month']}",
        "title": f"{NEWSLETTER_TITLE_PREFIX} - {week_info['display']}",
        "week_info": week_info,
        "created_at": datetime.now().isoformat(),
        "items": [item.to_dict() for item in items],
        "items_count": len(items),
        "review_candidates": [
            item.to_dict() for item in (review_candidates or [])
        ],
        "review_status": "draft"
    }


def save_newsletter(
    items: List[ContentItem],
    week_info: dict = None,
    review_candidates: List[ContentItem] = None,
) -> dict:
    """
    Save newsletter to both text and JSON formats
    
    Returns:
        Dictionary with file paths
    """
    if week_info is None:
        week_info = get_week_info()
    
    # Create directories
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    
    # File paths
    base_filename = f"newsletter_{week_info['year']}_{week_info['month']:02d}_week{week_info['week_of_month']}"
    
    text_path = os.path.join(OUTPUT_DIR, f"{base_filename}.txt")
    json_path = os.path.join(OUTPUT_DIR, f"{base_filename}.json")
    
    # Archive path (organized by year/month)
    archive_year_dir = os.path.join(ARCHIVE_DIR, str(week_info['year']))
    archive_month_dir = os.path.join(archive_year_dir, f"{week_info['month']:02d}")
    os.makedirs(archive_month_dir, exist_ok=True)
    archive_json_path = os.path.join(archive_month_dir, f"{base_filename}.json")

    # Dashboard data paths
    dash_archive_year = os.path.join(DASHBOARD_ARCHIVE_DIR, str(week_info['year']))
    dash_archive_month = os.path.join(dash_archive_year, f"{week_info['month']:02d}")
    os.makedirs(dash_archive_month, exist_ok=True)
    os.makedirs(DASHBOARD_PUBLIC_DATA_DIR, exist_ok=True)
    dash_archive_json_path = os.path.join(dash_archive_month, f"{base_filename}.json")
    dash_public_json_path = os.path.join(DASHBOARD_PUBLIC_DATA_DIR, f"{base_filename}.json")
    
    # Generate content
    text_content = generate_newsletter_text(items, week_info)
    json_content = generate_newsletter_json(items, week_info, review_candidates)
    
    # Save files
    with open(text_path, 'w', encoding='utf-8') as f:
        f.write(text_content)
    
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(json_content, f, ensure_ascii=False, indent=2)
    
    with open(archive_json_path, 'w', encoding='utf-8') as f:
        json.dump(json_content, f, ensure_ascii=False, indent=2)

    # Save to dashboard data directories
    with open(dash_archive_json_path, 'w', encoding='utf-8') as f:
        json.dump(json_content, f, ensure_ascii=False, indent=2)

    with open(dash_public_json_path, 'w', encoding='utf-8') as f:
        json.dump(json_content, f, ensure_ascii=False, indent=2)

    print(f"Newsletter saved:")
    print(f"  Text: {text_path}")
    print(f"  JSON: {json_path}")
    print(f"  Archive: {archive_json_path}")
    print(f"  Dashboard: {dash_archive_json_path}")
    
    return {
        "text_path": text_path,
        "json_path": json_path,
        "archive_path": archive_json_path,
        "text_content": text_content,
        "json_content": json_content
    }


if __name__ == "__main__":
    # Test newsletter generation
    test_items = [
        ContentItem(
            title="2026년 친환경 캠핑장 시설개선 지원사업 공고",
            url="https://example.com/1",
            source="정부24",
            description="중소기업청에서 친환경 캠핑장 시설개선을 위한 보조금 지원사업을 공고했습니다.",
            category="정책"
        ),
        ContentItem(
            title="글램핑 시장 전년 대비 30% 성장",
            url="https://example.com/2",
            source="한경",
            description="한국관광공사 발표에 따르면 글램핑 시장이 작년 대비 30% 성장했습니다.",
            category="트렌드"
        ),
    ]
    
    result = save_newsletter(test_items)
    print("\n--- Newsletter Text ---")
    print(result["text_content"])
