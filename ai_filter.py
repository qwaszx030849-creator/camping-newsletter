"""
AI 필터링 + 요약 시스템 (Claude API)
=====================================
Step 1: 수집된 콘텐츠에서 캠핑장 운영자에게 유용한 콘텐츠 선별
Step 2: 선별된 콘텐츠에 핵심 요약 생성

모델 선택 전략:
- 1순위: Sonnet 4.6 (높은 정확도, 주당 약 110원)
- 2순위: Haiku 4.5 (크레딧/쿼터 부족 시 자동 폴백, 주당 약 30원)
- 3순위: 규칙 기반 (API 키 없거나 모든 모델 실패 시)
"""
import os
import anthropic
import json
from editorial_policy import (
    same_article,
    publisher_key,
    evidence_summary,
    is_recent_article,
    fallback_insight,
    normalize_insight,
)
from typing import List
from collectors.base import ContentItem
from config import ANTHROPIC_API_KEY, NEWSLETTER_ITEMS_COUNT


# 모델 우선순위 (환경변수로 오버라이드 가능)
PRIMARY_MODEL = os.getenv("CLAUDE_PRIMARY_MODEL", "claude-sonnet-4-6")
FALLBACK_MODEL = os.getenv("CLAUDE_FALLBACK_MODEL", "claude-haiku-4-5-20251001")

# Claude API 클라이언트
_client = None
# 폴백 상태 메모이제이션 (한 번 폴백되면 같은 실행 동안 재시도 안 함)
_disabled_models: set = set()
GENERATION_STATUS = {"mode": "ai", "error": None}


def _get_client():
    global _client
    if _client is None and ANTHROPIC_API_KEY:
        _client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    return _client


def _is_quota_or_credit_error(err: Exception) -> bool:
    """크레딧/쿼터 부족 또는 모델 비활성 관련 에러인지 판단."""
    msg = str(err).lower()
    quota_signals = (
        "credit", "quota", "insufficient", "billing",
        "balance", "exceeded", "permission_error",
    )
    if any(sig in msg for sig in quota_signals):
        return True
    status = getattr(err, "status_code", None)
    return status in (402, 403, 429)


# ============================================================================
# Step 1: AI 필터링 - 캠핑장 운영자에게 유용한 콘텐츠 선별
# ============================================================================
FILTER_PROMPT = """당신은 캠핑장 사장님(캠지기)을 위한 주간 뉴스레터의 편집장입니다.
독자는 1~5명이 운영하는 소규모 캠핑장·글램핑장 대표입니다.

## 핵심 질문
후보마다 스스로 물어보세요: "이 글을 읽은 사장님이 이번 주에 무엇을 점검하거나, 바꾸거나, 결정할 수 있는가?"
답이 구체적인 한 문장으로 나오지 않으면 제외합니다.

## 이상적인 기사 예시
데일리안 「"1박 손님조차 없어" 불 꺼진 캠핑장」 같은 기사가 최우선입니다. 이 기사가 좋은 이유:
- 공신력 있는 수치: 캠핑 이용자 2023년 634만명 → 2024년 546만명, 신규 개업 2022년 547개 → 2025년 367개, 용품 구매액 감소와 1회 지출 증가
- 현장 운영자의 실제 결정과 결과: "텐트 사이트 절반을 카라반으로 바꿨더니 카라반 예약이 먼저 찬다"
- 손님 이탈의 구조적 원인: "가격은 올랐는데 화장실·개수대는 그대로"
- 제도 변화: 야영장 건축면적 기준 현실화 논의, 공영주차장 차박 금지 과태료
- 불편한 소식(수요 감소, 폐업, 매물 적체)도 운영 판단에 필요하면 선별합니다. 제목이 자극적이라는 이유로 빼지 않습니다.

## 우선순위
1순위: 캠핑 산업 동향·통계 기사, 전국 공통 제도·안전 변화(시행일·과태료·의무가 명시된 것), 운영자 인터뷰가 담긴 기사
2순위: 운영자가 직접 쓴 운영 경험(비용 구조, 인력 운영, 시설 전환, 가격 정책, 동계·장박 운영)과 그 결과
3순위: 사고·분쟁·배상 사례 중 과실 비율, 배상액, 판결 같은 구체적 결과가 있는 것
4순위: 손님 후기. 다른 캠핑장도 바로 점검할 수 있는 구체적 불만·칭찬(같은 가격인데 사이트 크기·주차 조건 차이 미고지, SNS 사진과 실제 차이, 청결, 소음 통제 실패, 응대)이 있을 때만. 최대 2개.

## 반드시 제외 (본문에 운영 팁이 섞여 있어도 제외)
- 판매·영업 글: 캠핑장 매매·매물·양도·임대·위탁운영 모집, "~사장님께" 형태의 영업 글, 자판기·키오스크·예약시스템·마케팅·세무·보험 상품 판매, 상담·견적·문의 유도, 연락처·오픈채팅 안내
- 협찬·체험단·원고료 표기 글, 경쟁 플랫폼·브랜드 홍보, 시공·설치 업체의 성공 사례형 홍보글
- 캠퍼 시점의 개인 기록: 캠핑일기, 장비·세팅 글(솔캠, 좌식세팅 등), 요리, "아이와 가볼만한곳" 류 여행 글, 날짜만 적힌 방문 일지
- 시사점이 "매너타임이 중요하다", "친절이 중요하다" 같은 일반론밖에 나오지 않는 후기
- 특정 지자체에만 해당하는 지원사업·공모·교육·행사, 지역 공공캠핑장 개장 단신
- 캠핑 용품·캠핑카·차박·노지, 펜션·카페·풀빌라 위주 글, 창업 일반론·프랜차이즈
- 이미 고른 글과 주제가 겹치는 글 (예: 책임보험 글 2개 → 수치·사례가 더 많은 1개만)

## 구성 원칙
- 산업 동향·통계 1~2개, 제도·안전 1~2개, 운영 사례 2~4개, 후기 최대 2개를 목표로 합니다.
- 한 호 안에서 의사결정 소재(가격, 시설, 안전, 인력, 고객관리)가 서로 겹치지 않게 분산합니다.
- {count}개는 최대치입니다. 기준을 통과한 글이 부족하면 적게 고르세요. 개수를 채우려고 약한 글을 넣지 마세요.
- 발췌만으로 광고인지 판단이 애매하면 제외합니다.
- reason에는 "사장님이 이번 주에 할 수 있는 일"을 씁니다. 그 문장을 쓸 수 없으면 선택하지 않습니다.

## 콘텐츠 목록
{content_list}

## 응답
유용한 순서대로 정렬해 JSON 배열로만 응답하세요.
```json
[
  {{"index": 0, "category": "산업동향", "reason": "텐트 사이트 비중과 객단가를 카라반·글램핑과 비교해 점검"}},
  {{"index": 3, "category": "리스크관리", "reason": "사고 발생 시 기록 양식(시각·장소·응대)을 관리실에 비치"}}
]
```

카테고리: 시즌운영, 시설안전, 물놀이안전, 위생관리, 운영노하우, 매출전략, 마케팅, 시설개선, 산업동향, 고객관리, 후기인사이트, 리스크관리, 장박운영 중 택 1"""


# ============================================================================
# Step 2: AI 요약 생성
# ============================================================================
SUMMARY_PROMPT = """아래 콘텐츠의 요약과 운영 인사이트를 작성하세요. 독자는 캠핑장 사장님이며, 원문을 클릭하기 전에 "무슨 일이 있었고, 나는 무엇을 하면 되는지"를 바로 알아야 합니다.

summary 작성 규칙 (2문장, 160자 이내, "~합니다" 체):
- 1문장: 원문에서 확인된 핵심 사실. 수치(인원, 금액, 비율, 연도, 과태료, 시행일)가 있으면 그대로 넣습니다.
- 2문장: 사장님이 이번 주에 점검하거나 실행할 구체적 행동 하나. "입실 안내문에 ~를 추가", "~를 사진으로 고지", "~를 기록 양식으로 비치"처럼 씁니다.
- 금지 표현: "~이 중요합니다", "~할 수 있습니다", "~를 참고할 수 있습니다", "리스크 관리의 출발점", "사례로 볼 수 있습니다" 같은 원론적 문장
- 라벨(확인된 강점, 참고할 부분 등)을 붙이지 않고, 제목을 반복하지 않습니다.
- 핵심 근거가 아닌 지역명은 뺍니다. 광고 문구는 빼고 팩트만 씁니다.
- 자료에 없는 수치, 성과, 인과관계는 만들지 않습니다. 검색 발췌만 있으면 원문 전체를 읽은 것처럼 단정하지 않습니다.

drop 판단:
- 다음 중 하나면 "drop": true로 표시하고 summary는 빈 문자열로 둡니다.
  · 판매·영업·매물·협찬 글로 판단됨
  · 캠퍼 개인 기록이라 운영 행동을 도출할 수 없음
  · 행동 문장이 일반론밖에 나오지 않음
- 억지로 시사점을 만들지 마세요. 약한 글을 빼는 것이 이 단계의 역할입니다.

## 콘텐츠 목록
{content_list}

## 응답
JSON 배열로만 응답하세요.
```json
[
  {{"index": 0, "drop": false, "summary": "캠핑 이용자는 2023년 634만명에서 2024년 546만명으로 줄었고 텐트 대신 카라반·글램핑 예약이 먼저 찬다는 운영자 증언이 나왔습니다. 사이트 유형별 최근 3개월 가동률을 비교해 전환 여부를 검토합니다.", "insight": {{
    "tags": ["운영", "시설"],
    "strength": "원문에서 확인되는 구체적 사실 한 줄",
    "customer_signal": "캠퍼가 실제로 좋거나 불편하다고 말한 점. 자료에 없으면 고객 반응 미확인",
    "lesson": "왜 다른 캠핑장 운영자에게 해당되는지",
    "apply": "우리 캠핑장에 적용하기 전 확인할 조건"
  }}}},
  {{"index": 1, "drop": true, "summary": "", "insight": {{}}}}
]
```

insight 작성 규칙:
- tags는 운영, 시설, 이벤트, 고객경험, 안전/리스크, 시즌, 시장동향 중 1~4개만 선택합니다.
- strength는 제목이 아니라 원문에서 확인되는 구체적 사실(수치, 운영 방식, 제도 내용)을 씁니다.
- customer_signal은 실제로 언급된 칭찬·불편만 씁니다. 없으면 "고객 반응 미확인"이라고 씁니다.
- lesson은 이 내용이 왜 다른 캠핑장에도 해당되는지 설명합니다.
- apply는 인력, 비용, 동선, 정원, 안전, 예약 조건 중 관련 있는 확인 질문이나 적용 조건을 씁니다.
- 확인되지 않은 매출, 예약률, 재방문 증가와 인과관계를 만들지 않습니다."""


INSIGHT_PROMPT = """아래 캠핑장 콘텐츠에서 운영자가 배울 점만 추려 구조화해주세요.
기사·후기에서 확인되는 수치, 제도, 시설, 동선, 응대, 고객 반응을 근거로 작성하고, 추측한 매출·예약률은 넣지 마세요.

모든 항목에 대해 반드시 아래 JSON 객체를 하나씩 반환하세요. JSON 배열 외의 문장은 쓰지 마세요.
{{
  "index": 0,
  "insight": {{
    "tags": ["운영", "시설"],
    "strength": "원문에서 확인되는 구체적인 사실",
    "customer_signal": "캠퍼가 실제로 좋았거나 불편했다고 언급한 점. 없으면 고객 반응 미확인",
    "lesson": "이 내용이 다른 캠핑장 운영자에게도 해당되는 구체적인 이유",
    "apply": "인력·비용·동선·정원·안전·예약 조건 중 확인할 적용 조건"
  }}
}}

작성 금지:
- "원문에서 확인되는 운영 사례", "후기에서 확인된 사실을 검토"처럼 내용을 반복하는 일반 문구
- "~이 중요합니다", "~할 수 있습니다" 같은 원론적 문장
- 자료에 없는 성과나 고객 반응

## 콘텐츠 목록
{content_list}
"""


def _call_claude(prompt: str) -> str:
    """Claude API 호출 (Sonnet → Haiku 자동 폴백)"""
    client = _get_client()
    if not client:
        GENERATION_STATUS.update(mode="evidence_fallback", error="missing_api_key")
        return ""

    models_to_try = [m for m in (PRIMARY_MODEL, FALLBACK_MODEL) if m not in _disabled_models]
    if not models_to_try:
        return ""

    for model in models_to_try:
        try:
            response = client.messages.create(
                model=model,
                max_tokens=6000,
                messages=[{"role": "user", "content": prompt}],
            )
            usage = getattr(response, "usage", None)
            if usage:
                print(f"    ✓ {model} 사용 (in={usage.input_tokens}, out={usage.output_tokens})")
            else:
                print(f"    ✓ {model} 사용")
            return response.content[0].text
        except Exception as e:
            if getattr(e, "status_code", None) == 401:
                GENERATION_STATUS.update(mode="evidence_fallback", error="invalid_api_key")
                _disabled_models.update((PRIMARY_MODEL, FALLBACK_MODEL))
                print("::warning::Anthropic authentication failed; replace ANTHROPIC_API_KEY. Evidence-only draft generated.")
                return ""
            GENERATION_STATUS.update(mode="evidence_fallback", error="api_unavailable")
            if _is_quota_or_credit_error(e):
                print(f"    ⚠ {model} 사용 불가 (크레딧/쿼터): {e}")
                _disabled_models.add(model)
                continue  # 다음 모델 시도
            print(f"    ✗ {model} 오류: {e}")
            return ""  # 일시적 네트워크 오류 등 → 규칙 기반 폴백

    print("    ⚠ 모든 Claude 모델 사용 불가 → 규칙 기반 필터로 폴백")
    return ""


def _parse_json_response(response_text: str) -> list:
    """JSON 응답 파싱"""
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\[', response_text):
        try:
            parsed, _ = decoder.raw_decode(response_text[match.start():])
            if isinstance(parsed, list):
                # Claude may occasionally serialize each object as a JSON
                # string inside the array. Normalize those records here so a
                # harmless formatting variation cannot abort the pipeline.
                records = []
                for value in parsed:
                    if isinstance(value, dict):
                        records.append(value)
                        continue
                    if isinstance(value, str):
                        try:
                            decoded = json.loads(value)
                        except (TypeError, json.JSONDecodeError):
                            continue
                        if isinstance(decoded, dict):
                            records.append(decoded)
                return records
        except json.JSONDecodeError:
            continue
    print("    JSON parsing error: valid JSON array not found")
    return []


def _has_specific_insight(insight: dict) -> bool:
    """Reject structurally valid but generic fallback insight text."""
    if not isinstance(insight, dict) or not insight.get("tags") or not insight.get("lesson"):
        return False
    generic = (
        "후기에서 확인된 사실과 편집자의 적용 제안을 나누어 검토합니다.",
        "원문에서 확인되는 운영 사례",
    )
    return not any(phrase in str(insight.get(key, "")) for phrase in generic for key in ("strength", "lesson"))


def _format_content_list(items: List[ContentItem]) -> str:
    """콘텐츠 목록을 프롬프트용 문자열로 변환"""
    lines = []
    for i, item in enumerate(items):
        desc = item.description[:700] if item.description else ""
        lines.append(f"[{i}] 제목: {item.title}")
        lines.append(f"    출처: {item.source}")
        lines.append(f"    내용: {desc}")
        lines.append("")
    return "\n".join(lines)


# ============================================================================
# 규칙 기반 필터 (Claude API 키 없을 때 + 강화 버전)
# ============================================================================

import re

# 제목에 하나라도 있으면 즉시 탈락 (hard reject)
_HARD_REJECT_TITLE = [
    # 부동산/매물/경매
    "매매", "분양", "임대", "경매", "급매", "매물", "매각", "부지",
    "토지", "건축 면적", "객실,", "할인 모텔", "숙박시설 허가",
    "양도", "매입 운영",
    "풀빌라", "리조트 캠핑장",
    # 펜션/카페/민박 위주 콘텐츠
    "펜션 매출", "카페 펜션", "카페 매출", "펜션 운영", "펜션 수익",
    "펜션 사장님", "민박 운영", "게스트하우스", "숙박업",
    # 업체 광고/홍보
    "CCTV", "에어컨", "벽걸이", "냉난방", "컨테이너", "시공",
    "설치후기", "세탁기", "건조기", "드론 조종", "배럴사우나",
    "온수욕조", "이동식 주택", "자부심", "1세대", "1등 건축가",
    "에코캐빈", "ODM", "반도에너지",
    "모듈러하우스", "모듈러 하우스", "완벽한 변신", "듀얼텍",
    # 난로/화목/펠렛 업체 광고
    "화목난로", "펠렛난로", "파이어우드", "벽난로 설치",
    # 마케팅 대행사 광고
    "마케팅 대행", "광고 대행", "퓨처랩", "대행사",
    "브랜드 메이킹", "상담 문의 드", "무료 상담",
    # MLM/자기계발/낚시
    "드림투유", "수익파이프라인", "마이너스였던 인생", "플러스로 바뀐",
    "런닝맨", "나는 솔로", "유재석", "진실은?", "충격",
    "네트워크 마케팅", "자기계발",
    # 방문 후기/여행
    "다녀왔", "다녀온", "방문 후기", "여행 후기", "여행 코스",
    "바로가기", "가볼만한 곳", "숨겨진 보석", "벚꽃", "단풍",
    "데이트 코스", "아이와 함께", "TOP 5", "TOP 10", "TOP 3",
    "할인 받는 팁", "할인받는 팁", "할인 받는법", "할인받는법",
    "할인 쿠폰", "할인 받기", "할인받기", "예약 숙소", "물놀이 명당",
    "행사 예고", "참가자발표", "참가자 발표", "정기 캠핑", "정캠",
    "뉴스레터",
    "지원사업 모집", "지원 사업 모집", "우수캠핑장 지원사업",
    "사업자 집합 안전교육", "집합 안전교육", "공모사업", "공모 사업",
    "정식 개장", "시설 19일 개장", "글램핑장 19일 개장",
    "글램핑 개장", "여름 관광객 맞이",
    # 캠핑 용품/장비
    "텐트 추천", "캠핑용품", "매트 추천", "침낭 추천", "그릴 추천",
    "필수템", "캠핑 준비물", "프롬비", "빅팬", "선풍기", "서큘레이터",
    "에어바운스", "해외직구",
    # 캠핑카/차량
    "캠핑카", "1톤", "캠핑트레일러", "캠핑카정비업", "캠핑카 정비",
    "중고 캠핑카", "루프탑", "차량용품", "캠지기 버스", "버스 빌려",
    # 음식
    "맛집", "먹방", "밀키트", "냉면", "레시피",
    # 차박/노지
    "차박", "노지 캠핑",
    # 구인/알바
    "알바 찾기", "알바 모집", "구인", "채용",
    # 자판기/무인
    "무인자판기", "무인 자판기", "자판기 창업", "키오스크 수익",
    # 블로그 광고 대행
    "마케팅 대행", "광고 대행", "블로그 광고", "효과 리포트",
    # 일반 창업/투자
    "소액수익형", "수익형 부동산", "투자 가이드",
    "캠핑장 창업", "야영장 창업", "창업·운영 질의응답", "창업 비용", "창업비용", "창업자금", "사업자금",
    "정비업창업", "프랜차이즈",
    # 특정 홍보성 사례
    "산으로간니모", "홍보글", "홍보 글",
    "시뮬레이터", "게임 특징", "게임 첫인상",
    "고향사랑기부", "지역 농특산물", "공동체 활력", "패트롤",
    # 6차 산업/농업
    "6차 산업", "관광농원", "농막",
    # 음식/식자재/주점 (캠핑장과 무관)
    "모찌", "도후", "이자카야", "주점", "식자재",
    "마켓오지", "감성주점", "포차", "안주",
    # 소비자용 가이드/안내
    "초보 가이드", "캠핑 초보", "이용 안내", "예약 및 이용",
    "장비 체크리스트", "캠핑 가이드 총정리",
    # 사이트 번호 후기 (방문 후기 패턴)
    "사이트 1번", "사이트 2번", "사이트 3번", "사이트 4번", "사이트 5번",
    "사이트 6번", "사이트 7번", "사이트 8번", "사이트 9번", "사이트 10번",
    # 질문글
    "배우고 싶어요", "알려주세요", "조언 부탁",
    "하고싶은데", "하고 싶은데", "뭐부터 알아봐",
    # 추천/소개 후기 패턴
    "캠핏 추천", "캠핑장 추천 후기", "방갈로까지", "수영장 카라반",
    "가족 추천", "예약 꿀팁", "인상깊었던", "캠핑 이웃",
    "홈페이지제작", "방방이", "키즈카페 인기 아이템", "산으로 간 니모",
]

_HARD_REJECT_TEXT = [
    "광고 대행사", "마케팅 대행사", "실행사만의 노하우", "파트너가 필요",
    "홈페이지제작", "예약률 30% 높이는 비밀", "키즈카페 인기 아이템",
    "요즘 캠핑장, 키즈카페, 펜션 사장님", "예약 꿀팁", "산으로 간 니모",
    "그래가", "그레가", "graega", "협찬", "체험단", "제휴마케팅", "커미션을 지급", "구매링크",
    "국성부동산매니지먼트", "원스톱", "더 늦기 전에 시작하세요",
    "무료 진단", "무료 컨설팅", "관리 전:", "관리 후:",
    "자부담", "신청서 제출", "모집합니다", "마케팅전략팀",
    "문화관광공사", "지자체 공모", "군청", "시청 관광과",
    "정식 개장하고 본격적인 운영", "여름 관광객들에게 선보인다",
    "통합예약시스템", "멤버쉽 대상으로", "멤버십 대상으로",
]

# 본문에 있으면 감점 (soft penalty)
_SOFT_NEGATIVE = [
    "문의하세요", "상담 문의", "무료 상담", "견적 문의",
    "지금 바로 문의", "중개 안내", "전문 중개",
    "제품구매 설치", "구매 문의", "설치 사례",
    "판매합니다", "할인 이벤트", "특별 할인",
    "할인 받는 팁", "할인받는 팁", "할인 받는법", "할인받는법",
    "제휴마케팅", "커미션", "파트너스", "구매링크", "협찬", "체험단",
    "대출", "금리", "한도", "융자",
    "카라반 매매", "중고 카라반",
    "펜션 추천", "펜션 후기", "민박",
    "모텔", "호텔", "리조트",
    # 펜션/카페 위주 본문
    "펜션 사장님", "카페 운영", "카페 사장님", "풀빌라 운영",
    "펜션 매출", "펜션 예약", "카페 매출",
    # 광고성 패턴
    "수천 건 이상의 설치", "고객 리뷰가 말해", "지금 바로",
    "상담 도와드리겠습니다", "문의 주시면", "전화 주세요",
    "효과 리포트", "성과 보고서",
    "산으로간니모", "프롬비", "빅팬", "에어바운스", "해외직구",
]

# 강한 긍정 신호 (운영자에게 직접 도움이 되는 내용)
_STRONG_POSITIVE = [
    # 매출/수익 (구체적)
    "매출 올리", "매출 상승", "매출 증가", "매출 극대화",
    "예약률 높", "예약률 상승", "예약 증가",
    "재방문율", "재방문 높", "고객 만족도",
    "재방문 후기", "또 가고 싶은", "다시 방문", "사장님 친절",
    "아이 체험", "체험 프로그램", "수영장 운영", "반려견", "애견",
    "사이트 간격", "사이트 배치", "청결", "화장실 깨끗", "샤워실 깨끗",
    # 운영 노하우
    "운영 노하우", "운영 전략", "운영 팁", "운영 비결",
    "성공 비결", "성공 사례", "성공한 캠핑장",
    "체크리스트", "체크인", "체크아웃",
    # 마케팅 실전
    "네이버플레이스", "상위노출", "마케팅 효과", "마케팅 성공",
    "인스타 마케팅", "블로그 마케팅",
    "예약 폭주", "입소문",
    # 시설 개선
    "리모델링 후", "시설 개선 후", "시설 투자 효과",
    "화장실 리모델링", "샤워실 개선",
    # 정부 지원
    "지원사업", "보조금", "지원금 신청", "국비",
    "야영장 안전", "야영장 활성화",
    # 비수기/성수기
    "비수기 매출", "비수기 전략", "성수기 대비",
    "장마", "집중호우", "폭염", "침수", "배수로", "대피",
    "물놀이 안전", "식중독", "온열질환", "태풍", "누전",
    # 산업 동향 (뉴스)
    "캠핑 시장", "캠핑 산업", "글램핑 시장", "야영장 등록",
    "캠핑 인구", "캠핑 트렌드",
    # 시장 수치/제도 변화 (데일리안형 기사)
    "캠핑 이용자", "실태조사", "개업", "폐업", "이용료", "객단가",
    "과태료", "시행령", "법 개정", "개정안", "가동률", "공실",
    "카라반으로", "글램핑으로", "수요 감소", "수요 이동",
]

# 소스별 보너스
_SOURCE_BONUS = {
    "네이버 뉴스": 3.0,
    "구글 뉴스": 3.0,
    "네이버 블로그": 0.0,
}

# 후보 풀에서 빈자리를 채울 때 최소 점수 (개수 채우기용 약한 글 방지)
MIN_FILL_SCORE = 4.0

# 판매/영업 글: 후기 인사이트가 있어도 무조건 탈락 (뉴스 제외)
_COMMERCIAL_TITLE = [
    "매매", "급매", "매물", "분양", "양도", "임대", "경매",
    "위탁운영", "위탁 운영", "사장님께", "사장님들께", "대표님께",
    "무료 상담", "상담 신청", "견적",
]
_COMMERCIAL_TEXT = [
    "원고료", "협찬", "제공받아", "체험단", "상담 문의", "무료 상담",
    "견적 문의", "카톡 상담", "카카오톡 상담", "오픈채팅", "문의 주시면",
    "전화 주세요", "매매가", "권리금", "가입 상담", "보험 상담", "상담 신청",
]
# 마케팅 업체의 검색 유입형 영업글. 일반적인 마케팅·데이터 분석 기사는
# 허용하되, 캠핑장 대상 서비스 판매 신호가 제목이나 본문에 드러난 경우만 차단한다.
_MARKETING_VENDOR_TITLE = [
    "캠핑장마케팅", "캠핑장 마케팅 업체", "캠핑장 광고", "마케팅 업체",
    "마케팅 회사", "마케팅 대행", "광고 대행", "홍보 대행", "광고 대행사",
    "마케팅 대행사", "상위노출", "검색광고", "플레이스 광고", "광고비",
]
_MARKETING_VENDOR_TEXT = [
    "마케팅 업체", "마케팅 회사", "마케팅 대행", "광고 대행", "홍보 대행",
    "대행사", "상위노출", "상위 노출", "검색광고", "플레이스 광고",
    "무료 진단", "성과 보장", "상담 문의", "견적 문의", "문의하기",
]
# 캠퍼 개인 기록(일기/장비세팅/여행): 모든 소스에서 탈락
_CAMPER_DIARY_TITLE = [
    "솔캠", "솔로캠핑", "좌식세팅", "좌식 세팅", "장비 세팅", "캠핑일기",
    "캠핑 일기", "가볼만한곳", "가볼만한 곳", "아이와 가볼", "동계캠",
    "브이로그",
]
_DIARY_DATE_PATTERN = re.compile(r"\d{6}\s*~\s*\d{6}")


def _is_commercial_or_diary(item: ContentItem) -> bool:
    """광고/영업 글과 캠퍼 개인 기록은 후기 인사이트 예외 없이 탈락."""
    title = (item.title or "").lower()
    combined = f"{item.title} {item.description}".lower()
    is_news = item.source in ("네이버 뉴스", "구글 뉴스")
    if not is_news:
        if any(t in title for t in _COMMERCIAL_TITLE):
            return True
        if any(t in combined for t in _COMMERCIAL_TEXT):
            return True
        if any(t in title for t in _MARKETING_VENDOR_TITLE):
            return True
        if any(t in combined for t in _MARKETING_VENDOR_TEXT):
            return True
    if any(t in title for t in _CAMPER_DIARY_TITLE):
        return True
    if _DIARY_DATE_PATTERN.search(title):
        return True
    return False


def _classify_category(item: ContentItem) -> str:
    """콘텐츠 카테고리 자동 분류"""
    text = f"{item.title} {item.description}".lower()
    if "장박" in text:
        return "장박운영"
    if any(w in text for w in ["책임보험", "배상책임", "과태료", "과실비율", "손해배상"]):
        return "리스크관리"
    if any(w in text for w in [
        "동계", "겨울철", "동파", "한파", "대설", "결빙", "난방 관리",
        "겨울 난방", "수도 배관", "겨울철 운영",
    ]):
        return "시즌운영"
    if any(w in text for w in [
        "안전정책", "안전기준", "안전관리", "안전 점검", "소방 안전",
        "화재 예방", "사고 예방", "안전사고 대응", "대피로", "전기 안전",
    ]):
        return "시설안전"
    # 시장 동향 기사가 '객단가/매출' 단어 때문에 매출전략(상한 2)으로 묶이지 않도록 먼저 판정
    if any(w in text for w in [
        "캠핑 시장", "숙박 시장", "시장 동향", "시장 규모", "시장 변화",
        "시장 조사", "캠핑 산업", "산업 동향", "캠핑 트렌드", "소비 트렌드",
        "통계", "성장", "인구", "데이터", "조사", "설문",
        "이용자", "실태조사", "개업", "폐업", "수요",
    ]):
        return "산업동향"
    if any(w in text for w in [
        "매출", "예약률", "객단가", "재방문율", "비수기 전략",
        "영업이익", "순이익", "수익 구조",
    ]):
        return "매출전략"
    if any(w in text for w in [
        "마케팅", "인스타", "플레이스", "상위노출", "블로그 마케팅",
        "검색 최적화", "sns", "홍보",
    ]):
        return "마케팅"
    if any(w in text for w in ["할로윈", "크리스마스", "어린이날", "추석 행사"]):
        return "시즌이벤트"
    if any(w in text for w in ["반려견", "애견", "울타리"]):
        return "반려견운영"
    if any(w in text for w in ["체험", "보물찾기", "영화 상영", "프로그램"]):
        return "키즈/체험"
    if any(w in text for w in ["매너타임", "소음"]):
        return "고객관리"
    if any(w in text for w in ["장마", "집중호우", "폭염", "태풍", "온열질환", "성수기 대비"]):
        return "시즌운영"
    if any(w in text for w in ["수영장", "물놀이", "익수", "구명조끼"]):
        return "물놀이안전"
    if any(w in text for w in ["식중독", "냉장", "교차오염", "원산지", "식품 위생"]):
        return "위생관리"
    if any(w in text for w in ["침수", "배수로", "분전함", "누전", "대피로", "사면"]):
        return "시설안전"
    if any(w in text for w in ["후기", "재방문", "친절", "청결", "아이", "수영장", "체험", "애견", "반려견", "사이트 간격"]):
        return "후기인사이트"
    if any(w in text for w in ["오버부킹", "배상책임", "배상", "위생", "원산지", "단속", "예약 취소"]):
        return "리스크관리"
    if any(w in text for w in ["인허가", "안전점검", "안전기준", "등록 기준", "민원"]):
        return "운영노하우"
    if any(w in text for w in ["시설", "리모델링", "화장실", "샤워", "사이트 조성", "데크"]):
        return "시설개선"
    if any(w in text for w in ["고객", "리뷰", "별점", "불만", "응대", "만족"]):
        return "고객관리"
    return "운영노하우"


def _has_review_insight(item: ContentItem) -> bool:
    """방문 후기라도 운영자가 벤치마킹할 포인트가 있으면 허용."""
    text = f"{item.title} {item.description}".lower()
    review_words = [
        "후기", "다녀왔", "다녀온", "방문기", "재방문", "또 가고",
        "추천 이유", "좋았던 점", "아쉬운 점",
    ]
    insight_words = [
        "사장님", "친절", "응대", "청결", "깨끗", "화장실", "샤워실",
        "개수대", "수영장", "물놀이", "아이", "체험", "프로그램",
        "반려견", "애견", "울타리", "사이트 간격", "사이트 배치",
        "그늘", "소음", "매너타임", "환불", "양도", "예약", "재방문",
        "불편", "개선", "관리",
    ]
    return any(w in text for w in review_words) and any(w in text for w in insight_words)


def _is_tax_advertorial(item: ContentItem) -> bool:
    """Reject tax-firm lead generation disguised as an operator article."""
    text = f"{item.title} {item.description}".lower()
    agency_terms = ("세무법인", "세무사", "세무회계", "세무대리", "세무 상담", "세무상담")
    tax_terms = ("세금", "세무", "절세", "신고", "환급", "플랫폼 정산", "매출")
    return any(term in text for term in agency_terms) and any(term in text for term in tax_terms)


def _is_hard_rejected(item: ContentItem) -> bool:
    """제목 기반 즉시 탈락 판정"""
    title = item.title.lower()
    combined = f"{item.title} {item.description}".lower()
    operator_context_words = [
        "운영", "캠지기", "예약률", "예약 관리", "리뷰 관리", "후기 관리",
        "재방문", "만족도", "고객 불만", "응대", "요금", "가격",
        "매출", "수익", "시설 개선", "리모델링", "안전", "인허가",
    ]
    has_operator_context = any(w in combined for w in operator_context_words)
    has_review_insight = _has_review_insight(item)
    has_lodging_data = (
        item.source in ("네이버 뉴스", "구글 뉴스")
        and any(w in combined for w in ("숙박", "호텔"))
        and any(w in combined for w in ("조사", "통계", "데이터", "설문"))
        and any(w in combined for w in ("마케팅", "예약", "만족도", "재방문"))
    )

    if _is_tax_advertorial(item):
        return True

    if _is_commercial_or_diary(item):
        return True

    excluded = ["파크골프", "마케팅 대행", "광고 대행", "플랫폼 관리",
                "단독 예약", "독점 예약", "플랫폼 입점", "상판", "시공업체",
                "무료 노지", "노지 캠핑", "제휴 마케팅", "수수료를 제공",
                "제공받을", "클라이언트", "노출하는 사람들", "요잇당",
                "스마트플레이스 활용 실전 전략", "후기이벤트", "시뮬레이터",
                "게임 특징", "게임 첫인상"]
    if any(term in combined for term in excluded):
        return True
    if any(term in title for term in ("차박지", "캠핑카", "전동 화물", "추천부탁", "가능한가요", "어떤 곳이 좋을까요")):
        return True
    if len((item.description or "").strip()) < 60:
        return True

    if _is_low_value_public_notice(item):
        return True

    local_region_terms = [
        "경상북도", "경상남도", "전라북도", "전라남도", "충청북도", "충청남도",
        "강원도", "경기도", "제주도", "서울시", "부산시", "대구시", "인천시",
        "광주시", "대전시", "울산시", "세종시",
        "양평군", "고창군", "완주군", "청도군", "무주군", "아산시",
    ]
    local_notice_terms = [
        "지원사업", "보조금", "공모", "모집", "교육 실시", "집합 안전교육",
        "선제 실시", "개장", "정식 개장", "시설 정비", "시설 개선비",
    ]
    if any(w.lower() in combined for w in local_region_terms) and any(
        w.lower() in combined for w in local_notice_terms
    ) and not has_review_insight:
        return True

    # 기존 '몰락/폐업/추락' 자극 제목 탈락 규칙은 제거함.
    # 수요 감소·폐업·매물 적체 기사도 운영 판단에 필요한 시장 정보이기 때문.

    competitor_promo_terms = [
        "그래가", "그레가", "graega", "협찬", "체험단", "제공받아", "원고료",
    ]
    if any(w.lower() in combined for w in competitor_promo_terms):
        return True

    # A missing date is rejected too: otherwise an undated cafe result could be years old.
    if not is_recent_article(item):
        return True

    for signal in _HARD_REJECT_TITLE:
        if signal == "숙박업" and has_lodging_data:
            continue
        if signal.lower() in title and not has_review_insight:
            return True

    for signal in _HARD_REJECT_TEXT:
        if signal.lower() in combined and not has_review_insight:
            return True
    # URL 패턴 기반 탈락
    url = item.url.lower()
    if any(domain in url for domain in ["pension114", "auction-run", "glorykorea"]):
        return True

    # 뉴스: 캠핑장이 핵심 주제인지 확인 (단순 언급만 있는 뉴스 제거)
    camping_words = ["캠핑장", "글램핑", "야영장", "오토캠핑", "캠지기"]
    if item.source in ["네이버 뉴스", "구글 뉴스"]:
        # 제목에 캠핑 관련 단어가 반드시 있어야 함
        title_has_camping = any(w in title for w in camping_words)
        industry_topic_words = [
            "캠핑 인구", "캠핑 시장", "캠핑 산업", "캠핑 트렌드",
            "야영장 등록", "글램핑 시장", "숙박업 데이터",
            "캠핑 이용자", "캠핑족", "캠핑 수요",
        ]
        title_has_industry_topic = any(w in title for w in industry_topic_words)
        if not title_has_camping and not has_lodging_data and not title_has_industry_topic:
            return True

    # 캠핑장 운영과 무관한 주제 (캠핑장이 언급만 되는 경우)
    irrelevant_topics = [
        "아파트", "분양권", "입주", "모델하우스", "부동산 시세",
        "가볼 만한 곳", "여행 코스", "관광지", "해변이 어우러",
    ]
    if any(w in combined for w in irrelevant_topics):
        if not has_review_insight:
            return True

    # 제품 광고/리뷰 패턴 탈락
    ad_patterns = [
        "구매 고객", "별점 5점", "쿠팡", "최저가", "할인 코드",
        "지금 바로 구매", "구매링크", "파트너스", "실사용 리뷰",
        "워터펌프", "정수기", "공기청정", "선풍기", "에어건",
        "송풍기", "충전식", "갓성비", "가성비 추천", "제품 리뷰",
        "자판기 판매", "자판기 매출", "생필품자판기", "무인판매기",
    ]
    if any(p.lower() in combined for p in ad_patterns):
        return True

    # 지방자치/정치/무관한 뉴스
    politics_words = ["시장 예비후보", "의회", "임시회", "공약 발표", "종량제",
                       "쓰레기", "패트롤", "자원회수시설"]
    if item.source in ["네이버 뉴스", "구글 뉴스", "정부지원"]:
        if any(w in combined for w in politics_words):
            return True

    # 정부지원/카페/지식iN: 제목에 캠핑 관련 단어 필수
    camp_check_sources = ["정부지원", "지식iN"]
    if item.source in camp_check_sources or item.source.startswith("카페:"):
        camp_words_title = ["캠핑장", "글램핑", "야영장", "오토캠핑", "캠지기", "카라반", "캠핑"]
        if not any(w in title for w in camp_words_title):
            return True

    # 카페: 방문 후기/소비자 관점 (운영자용이 아닌 콘텐츠)
    if item.source.startswith("카페:"):
        visitor_patterns = ["후기", "다녀왔", "다녀온", "캠핑 후기", "방문기",
                            "쉬고 온", "추천해요", "이야기~~~", "이야기~",
                            "예약 방법", "예약방법", "모이세요", "오픈합니다",
                            "1박", "2박", "미니멀", "캠이야기", "공지"]
        if any(p in title for p in visitor_patterns) and not has_operator_context and not has_review_insight:
            return True

    # 블로그: 제목이 펜션/카페 위주이고 캠핑장은 부수적 언급인 경우
    if item.source == "네이버 블로그":
        pension_cafe_words = ["펜션", "카페", "민박", "풀빌라", "게스트하우스", "숙박업"]
        camping_words_check = ["캠핑장", "오토캠핑", "야영장", "글램핑장", "캠지기"]
        title_has_pension = any(w in title for w in pension_cafe_words)
        title_has_camping = any(w in title for w in camping_words_check)
        # 제목에 펜션/카페가 있고 캠핑장이 없으면 탈락
        if title_has_pension and not title_has_camping:
            return True
        # 제목에서 펜션/카페가 캠핑장보다 먼저 나오면 탈락
        if title_has_pension and title_has_camping:
            first_pension = min((title.find(w) for w in pension_cafe_words if w in title), default=999)
            first_camping = min((title.find(w) for w in camping_words_check if w in title), default=999)
            if first_pension < first_camping:
                return True

    # 블로그: 캠핑장 단어가 제목에 없으면 운영자용일 가능성 매우 낮음
    if item.source == "네이버 블로그":
        camp_words_strict = ["캠핑장", "오토캠핑", "야영장", "글램핑장", "캠지기"]
        if not any(w in title for w in camp_words_strict):
            return True

    # 블로그: 방문 후기 패턴 (오토캠핑장 후기, ~ 후기 등 - 운영자가 아닌 소비자 후기)
    if item.source == "네이버 블로그":
        visitor_review_patterns = [
            "캠핑장 후기", "오토캠핑장 후기", "글램핑장 후기", "야영장 후기",
            "다녀온 ", "다녀왔", "방문 후기", "1박 2일", "1박2일",
            "이용 후기", "체험 후기",
        ]
        for p in visitor_review_patterns:
            if p in title and not has_operator_context and not has_review_insight:
                return True

    return False


def _rule_based_score(item: ContentItem) -> float:
    """규칙 기반 점수 (높을수록 유용)"""
    if _is_hard_rejected(item):
        return -999.0

    text = f"{item.title} {item.description}".lower()
    title = item.title.lower()
    score = 0.0
    if _has_review_insight(item):
        score += 2.0

    # 강한 긍정 신호
    for s in _STRONG_POSITIVE:
        if s.lower() in title:
            score += 4.0
        elif s.lower() in text:
            score += 2.0

    # 소프트 감점
    for s in _SOFT_NEGATIVE:
        if s.lower() in title:
            score -= 6.0
        elif s.lower() in text:
            score -= 2.0

    # 소스 보너스
    score += _SOURCE_BONUS.get(item.source, 0.0)
    if item.source.startswith("카페:"):
        score += 1.5

    # 운영자 대상 글 보너스
    owner_words = ["사장님", "대표님", "운영자", "캠지기", "관리인"]
    for w in owner_words:
        if w in text:
            score += 2.0

    # 날짜 보너스: 최근 글이면 가산
    if item.published_date:
        from datetime import datetime, timezone
        now = datetime.now()
        try:
            pub = item.published_date.replace(tzinfo=None) if item.published_date.tzinfo else item.published_date
            days_old = (now - pub).days
            if days_old <= 7:
                score += 3.0
            elif days_old <= 14:
                score += 1.5
            elif days_old > 90:
                score -= 3.0
        except:
            pass

    return score


def _extract_keywords(text: str) -> set:
    """텍스트에서 핵심 키워드 셋 추출"""
    # 한글 단어 2글자 이상만 추출
    words = re.findall(r'[가-힣]{2,}', text)
    return set(words)


def _deduplicate_similar(items: List[ContentItem]) -> List[ContentItem]:
    """유사한 내용의 기사 중복 제거 (제목+본문 키워드 겹침 기반)"""
    unique = []
    for item in items:
        if not any(same_article(item, previous) for previous in unique):
            unique.append(item)
    return unique


def _is_similar_topic(item: ContentItem, selected: List[ContentItem]) -> bool:
    """Reject the same article, not the same operational theme."""
    return any(same_article(item, previous) for previous in selected)


def _is_campground_review_candidate(item: ContentItem) -> bool:
    """방문 경험과 시설 관찰이 있는 캠핑장 후기를 식별한다."""
    if item.source != "네이버 블로그" and not item.source.startswith("카페:"):
        return False
    if _is_hard_rejected(item):
        return False
    title = (item.title or "").lower()
    text = f"{item.title} {item.description}".lower()
    title_markers = ("후기", "다녀", "방문", "추천", "이용", "솔직", "캠핑장")
    evidence_markers = (
        "화장실", "샤워실", "개수대", "사이트", "사장님", "매너타임",
        "수영장", "체험", "반려견", "애견", "청소", "동선", "울타리",
    )
    return any(marker in title for marker in title_markers) and any(
        marker in text for marker in evidence_markers
    )


def _ensure_review_mix(selected: List[ContentItem], pool: List[ContentItem], count: int) -> List[ContentItem]:
    """AI가 운영 기사만 고른 경우에도 참고용 후기 최소 3개를 보충한다."""
    result = list(selected)
    selected_urls = {item.url for item in result}
    review_count = sum(1 for item in result if _is_campground_review_candidate(item))
    if review_count >= min(3, count):
        return result[:count]

    candidates = sorted(
        (
            item for item in pool
            if item.url not in selected_urls
            and _is_campground_review_candidate(item)
            and _rule_based_score(item) >= 2.0
        ),
        key=_rule_based_score,
        reverse=True,
    )
    for candidate in candidates:
        if len(result) >= count or review_count >= min(3, count):
            break
        if _is_similar_topic(candidate, result):
            continue
        candidate.category = _classify_category(candidate)
        result.append(candidate)
        selected_urls.add(candidate.url)
        review_count += 1
    return result[:count]


def backfill_items_from_candidates(
    selected: List[ContentItem], candidates: List[ContentItem], count: int
) -> List[ContentItem]:
    """발행 직전 교체 후보 풀로 부족한 본문을 채운다."""
    result = _ensure_review_mix(selected, candidates, count)
    selected_urls = {item.url for item in result}
    for candidate in sorted(candidates, key=_rule_based_score, reverse=True):
        if len(result) >= count:
            break
        if candidate.url in selected_urls or _is_hard_rejected(candidate):
            continue
        if _is_similar_topic(candidate, result):
            continue
        result.append(candidate)
        selected_urls.add(candidate.url)
    return result[:count]


def _source_group(item: ContentItem) -> str:
    """소스 상한 적용을 위한 출처 그룹명."""
    if item.source.startswith("카페:"):
        return "카페"
    if item.source in ["네이버 뉴스", "구글 뉴스", "정부지원", "제도/안전"]:
        return "뉴스/제도"
    return item.source


def _is_low_value_public_notice(item: ContentItem) -> bool:
    """정부/날씨 단신처럼 운영 인사이트가 약한 공지성 소재를 제거."""
    source = _source_group(item)
    if source != "뉴스/제도":
        return False
    title = (item.title or "").lower()
    combined = f"{item.title} {item.description}".lower()
    weather_terms = [
        "오늘의 날씨", "날씨]", "호우 대비", "호우특보", "집중호우 대비",
        "비상 1단계", "재대본", "대비태세", "소나기", "체감온도",
        "폭우 예보", "많은 비", "기상청", "행정안전부",
    ]
    local_admin_terms = [
        "브리핑", "24시", "시장", "군수", "읍면동", "시민 목소리",
        "의회", "훈련", "을지연습", "관광동선", "국가유산",
    ]
    useful_terms = [
        "예약 취소", "환불", "오버부킹", "배상", "위생", "원산지",
        "소비자 평가", "만족도", "리뷰", "예약 플랫폼", "시장", "동향", "트렌드",
        "안전기준", "안전관리", "안전 점검", "화재 예방", "동파", "장박",
    ]
    if any(term in combined for term in useful_terms):
        return False
    if any(term in title or term in combined for term in weather_terms + local_admin_terms):
        return True
    return False


def _balance_items(items: List[ContentItem], pool: List[ContentItem], count: int) -> List[ContentItem]:
    """특정 출처/카테고리가 과도하게 몰리지 않도록 최종 선별 목록을 보정."""
    source_limits = {
        "지식iN": 1,
        "카페": count,
        "네이버 블로그": count,
        "뉴스/제도": 5,
    }
    default_category_limit = count
    category_limits = {
        # 후기 사례는 다른 운영 자료가 충분할 때만 5개 안팎으로 제한하고,
        # 후기만 수집된 주에는 목표 기사 수를 채울 수 있어야 합니다.
        "후기인사이트": count,
        "운영노하우": count,
        "시즌운영": 2,
        "장박운영": 2,
        "시설안전": 2,
        "물놀이안전": 1,
        "위생관리": 2,
        "리스크관리": 2,
        "산업동향": 3,
        "매출전략": 2,
        "고객관리": 2,
        "마케팅": 2,
    }

    known_categories = {
        "시즌운영", "시설안전", "물놀이안전", "위생관리", "운영노하우",
        "매출전략", "마케팅", "시설개선", "산업동향", "고객관리",
        "후기인사이트", "리스크관리", "시즌이벤트", "반려견운영",
        "키즈/체험", "장박운영",
    }
    business_categories = {"매출전략", "산업동향", "마케팅"}
    safety_season_categories = {"시설안전", "시즌운영", "장박운영", "리스크관리"}
    fixed_operator_categories = business_categories | safety_season_categories | {
        "운영노하우", "시설개선", "위생관리", "고객관리", "물놀이안전",
    }
    review_title_markers = ("후기", "추천", "다녀", "방문", "솔직", "예약 방법", "명소", "여행")
    operator_text_markers = (
        "매출", "예약률", "객단가", "비수기", "장박", "동계", "동파", "안전", "소방",
        "전기", "화재", "난방", "운영", "관리", "정책", "기준", "점검", "체크리스트",
        "수수료", "정산", "환불", "위생", "민원", "리스크", "시장", "동향", "통계", "데이터",
    )

    def selection_category(item: ContentItem) -> str:
        inferred = _classify_category(item)
        if inferred in business_categories or inferred in safety_season_categories:
            return inferred
        if item.category in business_categories:
            return inferred
        return item.category if item.category in known_categories else inferred

    def is_fixed_operator_item(item: ContentItem) -> bool:
        category = selection_category(item)
        if _source_group(item) == "뉴스/제도":
            return True
        title = (item.title or "").lower()
        text = f"{item.title} {item.description}".lower()
        if any(marker in title for marker in review_title_markers):
            return False
        return category in fixed_operator_categories and any(marker in text for marker in operator_text_markers)

    def is_review_like(item: ContentItem) -> bool:
        category = selection_category(item)
        if category in safety_season_categories:
            return not is_fixed_operator_item(item)
        if category == "후기인사이트":
            return True
        case_categories = {"반려견운영", "키즈/체험", "물놀이안전", "고객관리"}
        review_markers = ("후기", "추천", "다녀", "방문", "솔직", "이용")
        is_blog_or_cafe = item.source == "네이버 블로그" or item.source.startswith("카페:")
        return category not in business_categories and (
            _has_review_insight(item)
            or (category in case_categories and is_blog_or_cafe and any(marker in item.title for marker in review_markers))
        )

    def prioritize_operator_slots(selected_items: List[ContentItem]) -> List[ContentItem]:
        """Keep the first two newsletter slots useful even after later balancing."""
        operator_items = [item for item in selected_items if is_fixed_operator_item(item)]
        other_items = [item for item in selected_items if not is_fixed_operator_item(item)]
        return operator_items[:2] + other_items + operator_items[2:]

    all_pool = []
    seen_pool_urls = set()
    for candidate in list(items) + list(pool):
        if candidate.url not in seen_pool_urls:
            all_pool.append(candidate)
            seen_pool_urls.add(candidate.url)
    business_available = [
        candidate for candidate in all_pool
        if selection_category(candidate) in business_categories
        and is_fixed_operator_item(candidate)
        and not _is_hard_rejected(candidate)
    ]
    safety_season_available = [
        candidate for candidate in all_pool
        if selection_category(candidate) in safety_season_categories
        and is_fixed_operator_item(candidate)
        and not _is_hard_rejected(candidate)
    ]
    review_limit = 5 if len(business_available) >= 2 or len(safety_season_available) >= 2 else count

    selected = []
    selected_urls = set()
    source_count = {}
    category_count = {}
    publishers = {}
    review_count = 0

    def can_add(item: ContentItem, allow_review_overflow: bool = False) -> bool:
        if item.url in selected_urls or _is_hard_rejected(item):
            return False
        if _is_similar_topic(item, selected):
            return False
        publisher = publisher_key(item)
        # Large community cafes contain independent authors and campgrounds.
        publisher_limit = count if publisher.startswith("cafe.naver.com/") else 2
        if publishers.get(publisher, 0) >= publisher_limit:
            return False
        if is_review_like(item) and review_count >= review_limit and not allow_review_overflow:
            return False
        source = _source_group(item)
        if source_count.get(source, 0) >= source_limits.get(source, 3):
            return False
        cat = selection_category(item)
        if category_count.get(cat, 0) >= category_limits.get(cat, default_category_limit):
            return False
        return True

    def add(item: ContentItem) -> None:
        nonlocal review_count
        item.category = selection_category(item)
        selected.append(item)
        publisher = publisher_key(item)
        publishers[publisher] = publishers.get(publisher, 0) + 1
        selected_urls.add(item.url)
        source = _source_group(item)
        source_count[source] = source_count.get(source, 0) + 1
        category_count[item.category] = category_count.get(item.category, 0) + 1
        if is_review_like(item):
            review_count += 1

    # Keep at least two business/trend pieces whenever eligible material exists.
    priority_candidates = sorted(
        business_available,
        key=lambda candidate: _rule_based_score(candidate),
        reverse=True,
    )
    priority_target = min(2, len(priority_candidates), count)
    for candidate in priority_candidates:
        if sum(1 for selected_item in selected if selection_category(selected_item) in business_categories) >= priority_target:
            break
        if can_add(candidate):
            add(candidate)

    # Keep safety, winter preparation and long-stay operating material visible.
    safety_candidates = sorted(
        safety_season_available,
        key=lambda candidate: _rule_based_score(candidate),
        reverse=True,
    )
    safety_target = min(2, len(safety_candidates), max(0, count - len(selected)))
    for candidate in safety_candidates:
        if sum(1 for selected_item in selected if selection_category(selected_item) in safety_season_categories) >= safety_target:
            break
        if can_add(candidate):
            add(candidate)

    for item in items:
        if can_add(item):
            add(item)
        if len(selected) >= count:
            return prioritize_operator_slots(selected)

    # 후기 후보가 충분한데도 AI가 운영 기사만 골라 본문에서 사라지지 않도록
    # 운영 자료를 먼저 확보한 뒤, 운영자가 참고할 만한 후기 최대 3개를 보장한다.
    review_candidates = sorted(
        [
            candidate for candidate in all_pool
            if is_review_like(candidate) and not _is_hard_rejected(candidate)
        ],
        key=lambda candidate: _rule_based_score(candidate),
        reverse=True,
    )
    review_target = min(3, count)
    for candidate in review_candidates:
        if review_count >= review_target or len(selected) >= count:
            break
        if _rule_based_score(candidate) < MIN_FILL_SCORE:
            continue
        if can_add(candidate):
            add(candidate)

    scored_pool = [(item, _rule_based_score(item)) for item in pool if item.url not in selected_urls]
    scored_pool.sort(key=lambda x: x[1], reverse=True)

    for item, score in scored_pool:
        if score < MIN_FILL_SCORE:
            continue
        if can_add(item):
            add(item)
        if len(selected) >= count:
            break

    # If the source pool contains only usable reviews, do not publish a
    # short edition just because the normal review mix cap was reached.
    if len(selected) < count and review_limit >= count:
        for item, score in scored_pool:
            if score < MIN_FILL_SCORE or item.url in selected_urls:
                continue
            if can_add(item, allow_review_overflow=True):
                add(item)
            if len(selected) >= count:
                break

    return prioritize_operator_slots(selected)


def _rule_based_filter(items: List[ContentItem], count: int) -> List[ContentItem]:
    """강화된 규칙 기반 필터링"""
    print("    강화된 규칙 기반 필터링...")

    # 1단계: hard reject 제거
    candidates = [item for item in items if not _is_hard_rejected(item)]
    rejected = len(items) - len(candidates)
    print(f"    🚫 hard reject: {rejected}개 제거 → {len(candidates)}개 남음")

    # 1.5단계: 유사 제목 중복 제거
    candidates = _deduplicate_similar(candidates)

    # 2단계: 점수 계산 + 정렬
    scored = [(item, _rule_based_score(item)) for item in candidates]
    scored.sort(key=lambda x: x[1], reverse=True)

    # 3단계: 카테고리 다양성 확보 (같은 카테고리 최대 3개)
    category_count = {}
    result = []
    for item, sc in scored:
        if sc <= -5.0:
            continue
        cat = _classify_category(item)
        item.category = cat
        if category_count.get(cat, 0) >= 3:
            continue
        category_count[cat] = category_count.get(cat, 0) + 1
        result.append(item)
        if len(result) >= count:
            break

    # 부족하면 남은 것에서 채움
    if len(result) < count:
        existing_urls = {item.url for item in result}
        for item, sc in scored:
            if item.url not in existing_urls and sc > -5.0:
                item.category = _classify_category(item)
                result.append(item)
                if len(result) >= count:
                    break

    # summary 생성 (description 정리)
    result = _balance_items(result, candidates, count)

    for item in result:
        if not item.summary and item.description:
            # HTML 엔티티 정리 + 깔끔하게 자르기
            desc = item.description.replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            item.summary = evidence_summary(item)
        if not item.insight:
            item.insight = fallback_insight(item)

    print(f"    ✅ 최종 선별: {len(result)}개")
    for i, item in enumerate(result, 1):
        print(f"      {i}. [{item.category}] {item.title[:50]}...")

    return result[:count]


# ============================================================================
# 메인 파이프라인
# ============================================================================

def filter_content(items: List[ContentItem], count: int = NEWSLETTER_ITEMS_COUNT) -> List[ContentItem]:
    """
    메인 필터링 + 요약 파이프라인

    1. AI 필터링: 수집된 콘텐츠에서 유용한 것만 선별
    2. AI 요약: 선별된 콘텐츠에 핵심 요약 생성
    """
    print("\n" + "=" * 60)
    has_api = bool(ANTHROPIC_API_KEY)
    if has_api:
        mode = f"Claude AI (1순위: {PRIMARY_MODEL} / 2순위: {FALLBACK_MODEL})"
    else:
        mode = "규칙 기반 (API 키 없음)"
    print(f"  필터링 시작 [{mode}] ({len(items)}개 → {count}개)")
    print("=" * 60)

    if not items:
        return []

    eligible_items = [item for item in items if not _is_hard_rejected(item)]
    rejected = len(items) - len(eligible_items)
    if rejected:
        print(f"  사전 제외 필터: {rejected}개 제거 → {len(eligible_items)}개 후보")

    if not eligible_items:
        return []

    if not has_api:
        GENERATION_STATUS.update(mode="evidence_fallback", error="missing_api_key")
        return _rule_based_filter(eligible_items, count)

    # === Step 1: AI 필터링 ===
    print(f"\n  [Step 1] AI 필터링 ({len(eligible_items)}개 → {count}개)...")
    content_list = _format_content_list(eligible_items)
    prompt = FILTER_PROMPT.format(content_list=content_list, count=count)

    response = _call_claude(prompt)
    selections = _parse_json_response(response)

    if not selections:
        print("    AI 필터링 실패, 규칙 기반으로 폴백")
        return _rule_based_filter(eligible_items, count)

    filtered = []
    selected_urls = set()
    for sel in selections:
        idx = sel.get("index", -1)
        if 0 <= idx < len(eligible_items):
            item = eligible_items[idx]
            if _is_hard_rejected(item) or item.url in selected_urls or _is_similar_topic(item, filtered):
                continue
            selected_urls.add(item.url)
            item.category = sel.get("category", "기타")
            filtered.append(item)

    print(f"    선별 완료: {len(filtered)}개")
    for i, item in enumerate(filtered, 1):
        print(f"      {i}. [{item.category}] {item.title[:50]}...")

    if not filtered:
        return _rule_based_filter(eligible_items, count)

    balanced = _balance_items(filtered, eligible_items, count)
    balanced = _ensure_review_mix(balanced, eligible_items, count)
    if len(balanced) != len(filtered):
        print(f"    소스 균형 보정: {len(filtered)}개 → {len(balanced)}개")
    filtered = balanced

    # === Step 2: AI 요약 생성 ===
    print(f"\n  [Step 2] AI 요약 생성 ({len(filtered)}개)...")
    summary_content = _format_content_list(filtered)
    summary_prompt = SUMMARY_PROMPT.format(content_list=summary_content)

    summary_response = _call_claude(summary_prompt)
    summaries = _parse_json_response(summary_response)

    if summaries:
        drop_indices = set()
        for s in summaries:
            idx = s.get("index", -1)
            if 0 <= idx < len(filtered):
                if s.get("drop") is True:
                    drop_indices.add(idx)
                    continue
                filtered[idx].summary = s.get("summary", "")
                insight = normalize_insight(s.get("insight"))
                if _has_specific_insight(insight):
                    filtered[idx].insight = insight
        if drop_indices:
            for idx in sorted(drop_indices):
                print(f"    ✂ 요약 단계 제외: {filtered[idx].title[:50]}")
            filtered = [f for i, f in enumerate(filtered) if i not in drop_indices]
        print(f"    요약 생성 완료: {sum(1 for f in filtered if f.summary)}개")
    else:
        print("    요약 생성 실패, description 사용")
        for item in filtered:
            if not item.summary and item.description:
                item.summary = evidence_summary(item)

    missing_insights = [item for item in filtered if not _has_specific_insight(item.insight)]
    if missing_insights:
        print(f"\n  [Step 3] 운영 인사이트 보강 ({len(missing_insights)}개)...")
        insight_prompt = INSIGHT_PROMPT.format(
            content_list=_format_content_list(missing_insights)
        )
        insight_response = _call_claude(insight_prompt)
        insight_records = _parse_json_response(insight_response)
        for record in insight_records:
            idx = record.get("index", -1)
            if 0 <= idx < len(missing_insights):
                raw_insight = record.get("insight", record)
                insight = normalize_insight(raw_insight)
                if _has_specific_insight(insight):
                    missing_insights[idx].insight = insight
        print(
            f"    운영 인사이트 보강 완료: "
            f"{sum(1 for item in filtered if _has_specific_insight(item.insight))}/{len(filtered)}개"
        )

    for item in filtered:
        if not item.summary:
            item.summary = evidence_summary(item)
            GENERATION_STATUS.update(mode="evidence_fallback", error="incomplete_summaries")
        if not _has_specific_insight(item.insight):
            item.insight = fallback_insight(item)

    print("\n" + "-" * 60)
    print(f"  최종 결과: {len(filtered)}개")
    print("-" * 60)
    for i, item in enumerate(filtered, 1):
        print(f"   {i}. [{item.category}] {item.title[:50]}...")
        if item.summary:
            print(f"      → {item.summary[:60]}...")

    return filtered[:count]


def prepare_replacement_candidates(
    items: List[ContentItem],
    selected: List[ContentItem],
    limit: int = 60,
) -> List[ContentItem]:
    """Return extra review candidates that can refill X-ed newsletter slots."""
    selected_urls = {item.url for item in selected if item.url}
    candidates = []

    for item in items:
        if not item.url or item.url in selected_urls:
            continue
        if _is_hard_rejected(item) or _is_similar_topic(item, selected):
            continue
        if not item.category or item.category in ["釉붾줈洹?", "而ㅻ??덊떚", "블로그", "커뮤니티"]:
            item.category = _classify_category(item)
        item.score = _rule_based_score(item)
        if item.score <= -5.0:
            continue
        if not item.summary and item.description:
            desc = item.description.replace("&quot;", '"').replace("&amp;", "&")
            item.summary = evidence_summary(item)
        if not item.insight:
            item.insight = fallback_insight(item)
        candidates.append(item)

    candidates = _deduplicate_similar(candidates)
    candidates.sort(key=lambda item: item.score, reverse=True)
    # Round-robin topics so the replacement list does not start with one theme.
    buckets = {}
    for item in candidates:
        buckets.setdefault(item.category, []).append(item)
    candidates = []
    while any(buckets.values()):
        for bucket in buckets.values():
            if bucket:
                candidates.append(bucket.pop(0))

    selected = []
    source_count = {}
    publisher_count = {}
    candidate_source_limits = {"뉴스/제도": 4, "지식iN": 1, "카페": 50, "네이버 블로그": 50}
    for item in candidates:
        source = _source_group(item)
        if source_count.get(source, 0) >= candidate_source_limits.get(source, 6):
            continue
        publisher = publisher_key(item)
        publisher_limit = 3 if publisher.startswith("cafe.naver.com/") else 2
        if publisher_count.get(publisher, 0) >= publisher_limit:
            continue
        selected.append(item)
        source_count[source] = source_count.get(source, 0) + 1
        publisher_count[publisher] = publisher_count.get(publisher, 0) + 1
        if len(selected) >= limit:
            break
    return selected
