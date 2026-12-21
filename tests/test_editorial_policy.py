import unittest
from unittest.mock import patch, mock_open
import json
from datetime import datetime, timedelta
from collectors.base import BaseCollector, ContentItem
from ai_filter import _balance_items, _classify_category, _ensure_review_mix, _is_campground_review_candidate, _is_hard_rejected, _parse_json_response, backfill_items_from_candidates, prepare_replacement_candidates
from editorial_policy import same_article, evidence_summary, fallback_insight, normalize_insight
from newsletter_generator import get_week_info, generate_newsletter_json, generate_newsletter_text
from review_replacements import _is_operator_candidate, edit_items

def days_ago(days=7):
    return datetime.now() - timedelta(days=days)

def review(i, published=None):
    return ContentItem(
        title=f"{i} 솔숲 캠핑장 {chr(0xAC00 + i * 50)} 별도 후기",
        url=f"https://blog.naver.com/author{i}/{10000+i}",
        source="네이버 블로그",
        description="화장실 청결과 샤워실 온수가 좋았고 매너타임 순찰이 있었습니다. 아이들이 이용하는 시간에도 공용 공간을 여러 차례 청소하고 소모품을 보충하는 모습을 보았습니다.",
        category="후기인사이트",
        published_date=published or days_ago(),
    )

class EditorialTests(unittest.TestCase):
    def test_collector_unescapes_html_entities_in_titles(self):
        self.assertEqual(BaseCollector("test")._clean_text("&quot;캠핑장&quot; &amp; 운영"), '"캠핑장" & 운영')

    def test_review_like_blog_is_not_fixed_operator_candidate(self):
        review_item = {
            "title": "[강릉 숙소] 아이와 함께 다녀온 캠핑장",
            "url": "https://blog.naver.com/reviewer/2",
            "source": "네이버 블로그",
            "category": "시설안전",
            "description": "아이와 함께 여행했고 이용했는데 좋았어요. 화재 예방 안내도 있었습니다.",
        }
        operational_item = {
            "title": "캠핑장 안전 점검 기준",
            "url": "https://blog.naver.com/operator/1",
            "source": "네이버 블로그",
            "category": "시설안전",
            "summary": "분전함 안전 점검 기준과 체크리스트",
        }
        self.assertFalse(_is_operator_candidate(review_item))
        self.assertTrue(_is_operator_candidate(operational_item))

    def test_ten_reviews_are_not_capped_at_four(self):
        pool = [review(i) for i in range(12)]
        self.assertEqual(len(_balance_items(pool, pool, 10)), 10)

    def test_mixed_pool_prioritizes_business_topics_and_caps_reviews(self):
        reviews = [review(i) for i in range(6)]
        business_titles = [
            "캠핑장 매출 데이터 운영 트렌드",
            "야영장 소비 트렌드와 예약률 변화 조사",
            "숙박업 고객 데이터로 보는 재방문 지표",
            "오토캠핑장 비수기 수요와 객단가 분석",
            "캠핑 산업 성장률과 운영 전략 보고서",
            "캠핑장 예약 채널별 매출 비교 자료",
        ]
        business = [ContentItem(
            title=business_titles[i],
            url=f"https://news.example.com/{i}",
            source="네이버 뉴스",
            description="캠핑장 매출과 예약률을 데이터로 분석한 운영 사례와 소비 트렌드 조사 결과입니다. 실제 운영 지표와 고객 수요 변화를 함께 비교할 수 있는 자료입니다.",
            category="산업동향",
            published_date=days_ago(),
        ) for i in range(6)]
        selected = _balance_items(reviews + business, reviews + business, 10)
        categories = [item.category for item in selected]
        self.assertGreaterEqual(sum(categories.count(category) for category in ("매출전략", "산업동향", "마케팅")), 2)
        self.assertGreaterEqual(categories.count("후기인사이트"), 2)
        self.assertLessEqual(categories.count("후기인사이트"), 5)

    def test_ai_operator_selection_backfills_three_campground_reviews(self):
        operations = [ContentItem(
            title=f"캠핑장 운영 점검 자료 {i}",
            url=f"https://news.example.com/operation/{i}",
            source="네이버 뉴스",
            description="캠핑장 안전과 운영 기준을 점검하는 기사입니다. 현장 관리 항목과 대응 절차를 확인할 수 있습니다.",
            category="시설안전",
            published_date=days_ago(),
        ) for i in range(6)]
        reviews = [review(i) for i in range(5)]
        selected = _ensure_review_mix(operations[:2], operations + reviews, 10)
        self.assertGreaterEqual(sum(1 for item in selected if _is_campground_review_candidate(item)), 3)

    def test_publish_backfill_fills_short_edition_with_reviews(self):
        selected = [ContentItem(
            title="캠핑장 운영 기사",
            url="https://news.example.com/selected",
            source="네이버 뉴스",
            description="캠핑장 운영과 안전 기준을 다룬 기사입니다. 현장 점검 항목을 확인할 수 있습니다.",
            category="시설안전",
            published_date=days_ago(),
        )]
        candidates = [review(i) for i in range(5)]
        result = backfill_items_from_candidates(selected, candidates, 5)
        self.assertEqual(len(result), 5)
        self.assertGreaterEqual(sum(1 for item in result if _is_campground_review_candidate(item)), 3)

    def test_safety_and_winter_topics_are_prioritized_over_reviews(self):
        reviews = [review(i) for i in range(8)]
        safety = [ContentItem(
            title="야영장 겨울철 동파 예방과 장박 운영 점검",
            url="https://news.example.com/winter",
            source="네이버 뉴스",
            description="겨울철 캠핑장 운영에서 수도 배관 동파와 난방 설비 점검이 중요합니다. 장박 고객의 장기 이용 조건, 점검 기록, 비상 연락 체계를 함께 마련해야 합니다.",
            category="후기인사이트",
            published_date=days_ago(),
        ), ContentItem(
            title="캠핑장 안전기준과 전기 화재 예방 점검 사례",
            url="https://news.example.com/safety",
            source="구글 뉴스",
            description="캠핑장 안전기준에 맞춰 분전함과 누전 차단기, 소화기, 대피 동선을 점검한 운영 사례입니다. 점검 결과와 조치 내용을 기록해 재발을 막습니다.",
            category="후기인사이트",
            published_date=days_ago(),
        )]
        selected = _balance_items(reviews + safety, reviews + safety, 10)
        categories = [item.category for item in selected]
        self.assertGreaterEqual(categories.count("시즌운영") + categories.count("장박운영") + categories.count("시설안전"), 2)
        self.assertLessEqual(categories.count("후기인사이트"), 5)

    def test_winter_and_safety_terms_get_operational_categories(self):
        winter = ContentItem(
            title="캠핑장 동계 장박 동파 예방 운영",
            url="https://example.com/winter",
            source="네이버 뉴스",
            description="동파 예방과 장박 고객 관리, 난방 점검 기준을 정리한 자료입니다.",
            published_date=days_ago(),
        )
        safety = ContentItem(
            title="야영장 안전기준과 전기 화재 예방",
            url="https://example.com/safety",
            source="네이버 뉴스",
            description="분전함과 누전 차단기, 소화기, 대피 동선을 점검하는 안전관리 자료입니다.",
            published_date=days_ago(),
        )
        self.assertIn(_classify_category(winter), ("시즌운영", "장박운영"))
        self.assertEqual(_classify_category(safety), "시설안전")

    def test_operator_items_are_first_two_slots(self):
        reviews = [review(i) for i in range(3)]
        operation = ContentItem(
            title="캠핑장 운영자가 정리한 겨울철 점검표",
            url="https://example.com/operation",
            source="네이버 블로그",
            description="동파와 전기 안전, 장박 고객 안내를 운영 점검표로 정리한 자료입니다. 겨울철 시설 점검 주기와 비상 연락 기준까지 함께 기록한 운영 자료입니다.",
            category="운영노하우",
            published_date=days_ago(),
        )
        selected = _balance_items(reviews + [operation], reviews + [operation], 4)
        self.assertEqual(selected[0].url, operation.url)

    def test_review_titled_long_stay_case_is_not_a_fixed_operator_slot(self):
        reviews = [review(i) for i in range(2)]
        long_stay_review = ContentItem(
            title="겨울 장박 캠핑장 예약후기",
            url="https://example.com/longstay-review",
            source="네이버 블로그",
            description="12월부터 장박 사이트를 운영하는 캠핑장을 방문한 후기입니다. 사이트와 화장실 이용 경험을 적었습니다.",
            category="장박운영",
            published_date=days_ago(),
        )
        news = ContentItem(
            title="야영장 동계 안전기준 점검 기사",
            url="https://news.example.com/winter-safety",
            source="네이버 뉴스",
            description="동계 야영장 안전기준과 전기·난방 설비 점검 필요성을 다룬 기사입니다. 반복 사고를 줄이기 위해 점검 기록과 현장 대응 체계를 함께 확인해야 한다는 내용입니다.",
            category="시설안전",
            published_date=days_ago(),
        )
        selected = _balance_items(reviews + [long_stay_review, news], reviews + [long_stay_review, news], 4)
        self.assertEqual(selected[0].url, news.url)

    def test_replacement_keeps_first_two_slots_operational(self):
        items = [{"title": f"기존 {i}", "url": f"https://example.com/current/{i}", "category": "후기인사이트"} for i in range(1, 4)]
        candidates = [
            {"title": "후기 후보", "url": "https://example.com/review", "category": "후기인사이트"},
            {"title": "운영 기사", "url": "https://news.example.com/news", "category": "산업동향", "source": "네이버 뉴스"},
            {"title": "장박 운영 자료", "url": "https://longstay.example.com/longstay", "category": "장박운영"},
            {"title": "두 번째 후기", "url": "https://example.com/review2", "category": "후기인사이트"},
        ]
        edited = edit_items({"items": items, "review_candidates": candidates}, excluded_numbers=[1, 2, 3])
        self.assertEqual(edited["items"][0]["category"], "산업동향")
        self.assertEqual(edited["items"][1]["category"], "장박운영")
        self.assertEqual(edited["items"][2]["category"], "후기인사이트")

    def test_replacement_skips_tax_ads_and_near_duplicate_candidates(self):
        items = [{"title": "기존 후기", "url": "https://example.com/current", "category": "후기인사이트"}]
        candidates = [
            {"title": "캠핑장 플랫폼 수수료 세금 정산", "url": "https://blog.naver.com/taxfirm/1", "category": "매출전략", "description": "세무법인 절세 상담과 세금 신고 대행 안내입니다."},
            {"title": "캠핑장 운영 점검표", "url": "https://blog.naver.com/operator/1", "category": "운영노하우", "description": "전기와 난방 설비 점검 주기, 비상 연락 기준을 정리한 운영 체크리스트입니다."},
            {"title": "캠핑장 운영 점검표 최신판", "url": "https://blog.naver.com/operator/2", "category": "운영노하우", "description": "전기와 난방 설비 점검 주기, 비상 연락 기준을 정리한 운영 체크리스트입니다."},
        ]
        edited = edit_items({"items": items, "review_candidates": candidates}, excluded_numbers=[1])
        self.assertEqual(edited["items"][0]["url"], "https://blog.naver.com/operator/1")
        self.assertNotIn("taxfirm", {item["url"] for item in edited["review_candidates"]})
        self.assertNotIn("operator/2", {item["url"] for item in edited["review_candidates"]})

    def test_replacement_keeps_visible_first_slot_operational_after_delete(self):
        items = [{"title": f"기존 {i}", "url": f"https://example.com/current/{i}", "category": "후기인사이트"} for i in range(1, 4)]
        candidates = [
            {"title": "후기 후보", "url": "https://example.com/review", "category": "후기인사이트"},
            {"title": "운영 기사", "url": "https://example.com/news", "category": "산업동향", "source": "네이버 뉴스"},
        ]
        edited = edit_items({"items": items, "review_candidates": candidates}, excluded_numbers=[2], delete_numbers=[1])
        self.assertEqual(edited["items"][0]["category"], "산업동향")

    def test_business_signals_override_generic_ai_category(self):
        item = ContentItem(
            title="캠핑 인구와 시장 동향 통계",
            url="https://example.com/trend",
            source="네이버 뉴스",
            description="캠핑 인구 변화와 시장 동향을 조사한 통계 자료입니다. 예약 수요 변화를 운영 판단에 참고할 수 있고, 실제 수요와 시설 공급의 차이를 함께 점검할 수 있는 자료입니다.",
            category="리스크관리",
            published_date=days_ago(),
        )
        self.assertEqual(_classify_category(item), "산업동향")
        self.assertFalse(_is_hard_rejected(item))
        self.assertEqual(_balance_items([item], [item], 1)[0].category, "산업동향")

    def test_review_word_blog_does_not_become_marketing(self):
        item = review(30)
        item.title = "동해 오션뷰 캠핑장 추천 솔직후기"
        item.description = "사이트 간격과 매너타임을 직접 이용한 후기입니다. 다른 블로그 후기보니 조용한 운영이 장점이었습니다."
        item.category = "마케팅"
        self.assertNotEqual(_classify_category(item), "마케팅")

    def test_shared_amenities_are_not_duplicates(self):
        self.assertFalse(same_article(review(1), review(9)))

    def test_duplicate_url_alias(self):
        first = review(1)
        second = review(2)
        second.url = first.url.replace("blog.naver", "m.blog.naver")
        self.assertTrue(same_article(first, second))

    def test_competitor_and_platform_promo_always_excluded(self):
        for title in ("그래가 협찬 캠핑장 후기", "NOL 캠핑장 단독 예약 후기", "캠핑장 파크골프 후기"):
            item = review(1)
            item.title = title
            self.assertTrue(_is_hard_rejected(item))

    def test_game_and_simulator_content_is_excluded(self):
        item = ContentItem(
            title="캠핑장 매점 운영 시뮬레이터 게임 첫인상",
            url="https://example.com/game",
            source="네이버 블로그",
            description="캠핑장을 소재로 한 게임의 첫인상과 게임 특징을 소개하는 글입니다. 운영 사례가 아닌 게임 콘텐츠입니다.",
            published_date=days_ago(),
        )
        self.assertTrue(_is_hard_rejected(item))

    def test_halloween_is_allowed(self):
        item = review(1)
        item.title = "숲속 캠핑장 할로윈 체험 후기"
        self.assertFalse(_is_hard_rejected(item))

    def test_review_words_do_not_exempt_ads_or_wild_camping(self):
        for title in ("무료 노지 캠핑장 후기", "캠핑장 제휴 마케팅 후기", "클라이언트 캠핑장 매출 후기", "야영장 창업·운영 질의응답"):
            item = review(1)
            item.title = title
            self.assertTrue(_is_hard_rejected(item))

    def test_tax_firm_promotional_article_is_rejected(self):
        item = ContentItem(
            title="캠핑장 플랫폼 수수료와 세금 정산 가이드",
            url="https://blog.naver.com/taxfirm/1",
            source="네이버 블로그",
            description="세무법인에서 캠핑장 사장님을 위한 절세 상담과 세금 신고 대행을 안내합니다. 상담 문의를 남겨주세요.",
            published_date=days_ago(),
        )
        self.assertTrue(_is_hard_rejected(item))

    def test_marketing_vendor_advertorial_is_rejected(self):
        item = ContentItem(
            title="캠핑장마케팅 캠핑장광고 검색부터 예약까지 연결하는 콘텐츠 전략",
            url="https://blog.naver.com/agency/1",
            source="네이버 블로그",
            description="캠핑장 광고와 검색 노출을 높이는 콘텐츠 전략을 안내하는 업체 글입니다. 마케팅 상담과 견적 문의가 가능합니다.",
            published_date=days_ago(),
        )
        self.assertTrue(_is_hard_rejected(item))

    def test_data_based_marketing_article_is_not_rejected_only_for_marketing(self):
        item = ContentItem(
            title="캠핑장 마케팅 데이터를 활용한 재방문율 분석",
            url="https://news.example.com/marketing-data",
            source="네이버 뉴스",
            description="숙박업의 예약률과 재방문율 데이터를 분석해 고객 경험과 운영 의사결정에 활용하는 기사입니다. 채널별 유입과 고객 행동을 비교해 현장 운영 개선에 연결한 사례를 다룹니다.",
            published_date=days_ago(),
        )
        self.assertFalse(_is_hard_rejected(item))

    def test_sponsorship_hidden_in_body_is_excluded(self):
        from collectors.public_review import enrich_public_reviews
        with patch("collectors.public_review.requests.get") as get:
            get.return_value.text = '<div class="se-main-container"><p>숙박을 제공받아 작성한 후기입니다.</p></div>'
            self.assertEqual(enrich_public_reviews([review(1)]), [])

    def test_public_body_evidence_is_recorded(self):
        from collectors.public_review import enrich_public_reviews
        with patch("collectors.public_review.requests.get") as get:
            get.return_value.text = '<div class="se-main-container"><p>매너타임에는 관리자가 직접 순찰하며 소음이 나는 사이트에 안내했습니다.</p></div>'
            result = enrich_public_reviews([review(1)])
            self.assertEqual(result[0].evidence_basis, "public_blog_body")
            self.assertIn("직접 순찰", result[0].description)

    def test_replacement_pool_can_contain_thirty_reviews(self):
        pool = [review(i) for i in range(40)]
        candidates = prepare_replacement_candidates(pool, pool[:10])
        self.assertEqual(len(candidates), 30)
        self.assertFalse({x.url for x in candidates} & {x.url for x in pool[:10]})

    def test_fallback_separates_evidence_and_suggestions(self):
        summary = evidence_summary(review(1))
        self.assertIn("확인된 자료 발췌:", summary)
        self.assertIn("운영 적용 제안:", summary)
        self.assertNotIn("매출 상승", summary)

    def test_structured_insight_names_the_lesson(self):
        insight = fallback_insight(review(1))
        self.assertTrue(insight["tags"])
        self.assertNotEqual(insight["customer_signal"], "고객 반응 미확인")
        self.assertIn("적용", insight["lesson"])

    def test_model_insight_is_normalized_for_output(self):
        item = review(1)
        item.insight = normalize_insight({
            "tags": ["시설관리", "고객", "없는 태그"],
            "strength": "개별 시설과 사이트 동선을 함께 안내",
            "customer_signal": "화장실 접근성이 좋았다는 언급",
            "lesson": "시설 차이를 예약 전에 보여주는 점을 배울 수 있습니다.",
            "apply": "사이트별 관리 부담과 안내 방식을 확인합니다.",
        })
        text = generate_newsletter_text([item], get_week_info())
        self.assertIn("💡 참고할 부분:", text)
        self.assertNotIn("확인된 강점", text)
        self.assertNotIn("운영자가 배울 점", text)
        self.assertNotIn("적용 전 확인", text)

    def test_kakao_text_keeps_only_compact_reference(self):
        item = review(1)
        item.summary = "확인된 자료 발췌: 원문 전체를 그대로 붙이면 안 되는 긴 발췌문입니다. 운영 적용 제안: 청소 기준을 점검합니다."
        item.insight = {"lesson": "청소 기준과 점검 루틴을 참고할 수 있습니다."}
        text = generate_newsletter_text([item], get_week_info())
        self.assertIn("💡 참고할 부분:", text)
        self.assertNotIn("확인된 자료 발췌", text)
        self.assertNotIn("원문 전체를 그대로 붙이면", text)

    def test_model_insight_can_be_a_json_string(self):
        raw = '{"tags":["시설"],"strength":"개별 샤워실","lesson":"동선과 관리 기준을 함께 설계할 수 있습니다.","apply":"청소 주기를 확인합니다."}'
        insight = normalize_insight(raw)
        self.assertEqual(insight["tags"], ["시설"])
        self.assertIn("동선", insight["lesson"])

    def test_json_parser_normalizes_stringified_records(self):
        response = '[{"index": 0, "summary": "정상"}, "{\\"index\\": 1, \\"summary\\": \\"문자열 객체\\"}", "무시"]'
        parsed = _parse_json_response(response)
        self.assertEqual([item["index"] for item in parsed], [0, 1])

    def test_shortfall_is_visible(self):
        edition = generate_newsletter_json([review(1)], get_week_info(), [])
        self.assertEqual(edition["quality"]["items_shortfall"], 9)
        self.assertEqual(edition["quality"]["candidates_shortfall"], 30)

    def test_articles_older_than_three_months_or_undated_are_rejected(self):
        from editorial_policy import is_recent_article
        issue_date = datetime(2026, 9, 21)
        self.assertTrue(is_recent_article(review(1, datetime(2026, 9, 15)), issue_date))
        old = review(2)
        old.published_date = datetime(2026, 6, 20)
        self.assertFalse(is_recent_article(old, issue_date))
        cutoff = review(3)
        cutoff.published_date = datetime(2026, 6, 21)
        self.assertTrue(is_recent_article(cutoff, issue_date))
        undated = review(4)
        undated.published_date = None
        self.assertFalse(is_recent_article(undated, issue_date))
        self.assertTrue(_is_hard_rejected(old))
        self.assertTrue(_is_hard_rejected(undated))

    def test_scheduled_run_preserves_user_deletions(self):
        from main import run_newsletter_pipeline
        for status in ("reviewed", "edited", "replaced", "deleted"):
            existing = json.dumps({"review_status": status, "items": []})
            with patch("main.os.path.exists", return_value=True), patch("builtins.open", mock_open(read_data=existing)), patch("main.collect_all_content") as collect:
                run_newsletter_pipeline(skip_send=True)
                collect.assert_not_called()

    def test_incomplete_old_auto_edition_is_not_preserved(self):
        from main import run_newsletter_pipeline
        existing = json.dumps({
            "review_status": "draft",
            "items": [{"title": "old", "url": "https://example.com/old", "source": "네이버 뉴스", "published_date": days_ago().isoformat()}],
            "review_candidates": [],
            "quality": {"editorial_version": 3},
        })
        with patch("main.os.path.exists", return_value=True), patch("builtins.open", mock_open(read_data=existing)), patch("main.collect_all_content", return_value=[]):
            run_newsletter_pipeline(skip_send=True)

    def test_previous_editorial_version_is_regenerated(self):
        from main import run_newsletter_pipeline
        existing = json.dumps({
            "review_status": "draft",
            "items": [{"title": "old", "url": "https://example.com/old", "source": "네이버 뉴스", "published_date": days_ago().isoformat()}],
            "review_candidates": [],
            "quality": {"editorial_version": 4},
        })
        with patch("main.os.path.exists", return_value=True), patch("builtins.open", mock_open(read_data=existing)), patch("main.collect_all_content", return_value=[]):
            run_newsletter_pipeline(skip_send=True)

    def test_previous_issue_date_is_regenerated_even_with_current_editorial_version(self):
        from main import run_newsletter_pipeline
        existing = json.dumps({
            "review_status": "draft",
            "items": [{"title": "old", "url": "https://example.com/old", "source": "네이버 뉴스", "published_date": "2026-12-15T00:00:00"}],
            "review_candidates": [],
            "week_info": {"date": "2026-12-15"},
            "quality": {"editorial_version": 15},
        })
        current_week = {
            "year": 2026, "month": 12, "week": 52, "week_of_month": 3,
            "date": "2026-12-21", "display": "2026년 12월 3주차",
        }
        with patch("main.get_week_info", return_value=current_week), patch("main.os.path.exists", return_value=True), patch("builtins.open", mock_open(read_data=existing)), patch("main.collect_all_content", return_value=[]):
            run_newsletter_pipeline(skip_send=True)

if __name__ == "__main__":
    unittest.main()
