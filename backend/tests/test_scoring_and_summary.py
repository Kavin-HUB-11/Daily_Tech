from datetime import datetime, timedelta, timezone

from app.processing.scoring import (
    LEVEL_CRITICAL,
    LEVEL_IMPORTANT,
    LEVEL_INTERESTING,
    StoryScoreInput,
    score_story,
)
from app.processing.summary import (
    HEADLINE_ONLY_TEXT,
    Evidence,
    FeedDescriptionSummarizer,
    OllamaSummarizer,
    SummarizerUnavailable,
)

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
BIG_IMPACT = ("Critical zero-day breach actively exploited in a platform used by millions; "
              "the company will acquire rival for 2 billion dollars and launch a patch")


def strong(**overrides) -> StoryScoreInput:
    base = dict(latest_published_at=NOW - timedelta(hours=2), credibility_max=0.95,
                impact_text=BIG_IMPACT, publisher_count=4, distinct_headlines=4,
                classification_strength=1.0, verification_status="confirmed")
    base.update(overrides)
    return StoryScoreInput(**base)


def test_strong_confirmed_multi_publisher_story_is_critical_with_explanation():
    result = score_story(strong(), now=NOW)
    assert result.level == LEVEL_CRITICAL
    assert result.score >= 70
    names = [c["component"] for c in result.explanation["components"]]
    assert names == ["freshness", "credibility", "industry_impact",
                     "independent_coverage", "event_significance", "technology_relevance"]
    assert all(c["reason"] for c in result.explanation["components"])
    assert round(sum(c["points"] for c in result.explanation["components"]), 1) == result.score


def test_rumour_cannot_be_critical_and_the_cap_is_recorded():
    result = score_story(strong(verification_status="rumour"), now=NOW)
    assert result.level == LEVEL_IMPORTANT
    assert result.explanation["caps"][0]["rule"] == "verification"


def test_unverified_cannot_be_critical():
    assert score_story(strong(verification_status="unverified"), now=NOW).level == LEVEL_IMPORTANT


def test_single_independent_publisher_cannot_be_critical():
    result = score_story(strong(publisher_count=1, distinct_headlines=1), now=NOW)
    assert result.level == LEVEL_IMPORTANT
    assert any(c["rule"] == "single_publisher" for c in result.explanation["caps"])


def test_syndicated_copies_do_not_inflate_coverage():
    # Ten publishers reposting one press release count as one headline.
    reposted = score_story(strong(publisher_count=10, distinct_headlines=1), now=NOW)
    independent = score_story(strong(publisher_count=4, distinct_headlines=4), now=NOW)
    coverage = {c["component"]: c for c in reposted.explanation["components"]}["independent_coverage"]
    assert coverage["value"] == 0.25
    assert reposted.score < independent.score


def test_old_weak_story_is_interesting():
    weak = StoryScoreInput(latest_published_at=NOW - timedelta(days=20), credibility_max=0.5,
                           impact_text="A small update to a tool", publisher_count=1,
                           distinct_headlines=1, classification_strength=0.0,
                           verification_status="reported")
    result = score_story(weak, now=NOW)
    assert result.level == LEVEL_INTERESTING
    freshness = result.explanation["components"][0]
    assert freshness["value"] == 0.0


def test_missing_publication_date_scores_zero_freshness_with_reason():
    result = score_story(strong(latest_published_at=None), now=NOW)
    freshness = result.explanation["components"][0]
    assert freshness["points"] == 0
    assert "no publication date" in freshness["reason"]


def test_freshness_decays_with_age():
    fresh = score_story(strong(latest_published_at=NOW - timedelta(hours=1)), now=NOW).score
    day_old = score_story(strong(latest_published_at=NOW - timedelta(hours=30)), now=NOW).score
    assert fresh > day_old


def test_summary_uses_only_sentences_from_the_source():
    description = ("The agent SDK is now available to developers in India. "
                   "It packages the tool loop used internally by the company. "
                   "Read more at the publisher site for pricing details.")
    result = FeedDescriptionSummarizer().summarize(
        "Anthropic releases Claude agent SDK",
        [Evidence("Anthropic releases Claude agent SDK", "Mint", description)],
    )
    assert result.grounded
    assert result.method == "feed_description_v1"
    assert "Read more" not in result.text
    for sentence in ["The agent SDK is now available to developers in India.",
                     "It packages the tool loop used internally by the company."]:
        assert sentence in result.text


def test_headline_only_story_is_labelled_not_expanded():
    result = FeedDescriptionSummarizer().summarize(
        "Anthropic releases Claude agent SDK",
        [Evidence("Anthropic releases Claude agent SDK", "Mint", "Anthropic releases Claude agent SDK")],
    )
    assert not result.grounded
    assert result.method == "headline_only"
    assert result.text == HEADLINE_ONLY_TEXT


def test_summary_is_capped_at_three_sentences():
    description = " ".join(f"Sentence number {i} is clearly long enough to count." for i in range(6))
    result = FeedDescriptionSummarizer().summarize("Headline", [Evidence("Headline", "P", description)])
    assert result.sentence_count == 3


def test_repeated_sentences_across_sources_are_not_duplicated():
    line = "The regulator opened a formal review of the platform this week."
    result = FeedDescriptionSummarizer().summarize(
        "Regulator opens review",
        [Evidence("A", "P1", line), Evidence("B", "P2", line + " Officials gave no timeline.")],
    )
    assert result.text.count(line) == 1


def test_optional_ollama_summariser_reports_unavailable_until_configured():
    summariser = OllamaSummarizer(base_url=None)
    assert not summariser.available()
    try:
        summariser.summarize("H", [])
    except SummarizerUnavailable:
        pass
    else:
        raise AssertionError("expected SummarizerUnavailable")
