from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db.models import Article, Story
from app.services.stories import process_pending_articles
from tests.builders import add_article, add_source

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
T = datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc)


def stories(session):
    return session.scalars(select(Story).order_by(Story.id)).all()


def test_three_publishers_about_one_event_become_one_story_with_all_links(session):
    src = add_source(session, "ai-news", credibility=0.7)
    a = add_article(session, src, title="Anthropic releases Claude agent SDK for developers",
                    url="https://a.example/1", publisher="The Economic Times", published_at=T,
                    summary="The SDK packages the agent loop used internally.")
    b = add_article(session, src, title="Anthropic releases Claude Agent SDK for developers worldwide",
                    url="https://b.example/2", publisher="Mint", published_at=T + timedelta(hours=1))
    c = add_article(session, src, title="Anthropic releases Claude Agent SDK for developers",
                    url="https://c.example/3", publisher="Analytics India Magazine",
                    published_at=T + timedelta(hours=2))

    report = process_pending_articles(session, now=NOW)
    session.expire_all()

    assert report.articles_failed == 0
    assert len(stories(session)) == 1
    story = stories(session)[0]
    assert story.publisher_count == 3
    assert story.article_count == 3
    assert {x.url for x in session.scalars(select(Article).where(Article.story_id == story.id))} == {
        a.url, b.url, c.url}
    # The two identical headlines (ET and AIM) count once as headlines.
    assert story.distinct_headline_count == 2


def test_original_articles_are_not_modified_beyond_processing_fields(session):
    src = add_source(session, "ai-news")
    art = add_article(session, src, title="Anthropic releases Claude agent SDK",
                      url="https://a.example/1", publisher="Mint", published_at=T,
                      summary="Original summary text.")
    process_pending_articles(session, now=NOW)
    session.expire_all()
    row = session.get(Article, art.id)
    assert row.title == "Anthropic releases Claude agent SDK"
    assert row.url == "https://a.example/1"
    assert row.summary == "Original summary text."
    assert row.processing_status == "done"


def test_same_publisher_repost_is_a_duplicate_and_adds_no_publisher(session):
    src = add_source(session, "ai-news")
    original = add_article(session, src, title="Anthropic releases Claude agent SDK",
                           url="https://a.example/1", publisher="Mint", published_at=T)
    repost = add_article(session, src, title="Anthropic releases Claude agent SDK",
                         url="https://a.example/1?from=feed", publisher="Mint",
                         published_at=T + timedelta(hours=1))
    process_pending_articles(session, now=NOW)
    session.expire_all()

    assert len(stories(session)) == 1
    story = stories(session)[0]
    assert story.publisher_count == 1
    assert story.article_count == 1  # originals only
    dup = session.get(Article, repost.id)
    assert dup.duplicate_of_article_id == original.id
    assert dup.story_id == story.id  # kept and linked, never displayed as its own story


def test_unrelated_stories_from_the_same_company_stay_separate(session):
    src = add_source(session, "ai-news")
    add_article(session, src, title="Anthropic releases Claude agent SDK for developers",
                url="https://a.example/1", publisher="Mint", published_at=T)
    add_article(session, src, title="Anthropic hires former Google executive as CFO",
                url="https://b.example/2", publisher="Reuters", published_at=T + timedelta(hours=2))
    process_pending_articles(session, now=NOW)
    assert len(stories(session)) == 2


def test_rival_company_headlines_with_shared_generic_words_stay_separate(session):
    src = add_source(session, "hw-news", categories="Hardware and Semiconductors")
    add_article(session, src, title="NVIDIA unveils new Blackwell GPU for data centers",
                url="https://a.example/1", publisher="Tom's Hardware", published_at=T)
    add_article(session, src, title="AMD unveils new MI400 GPU for data centers",
                url="https://b.example/2", publisher="Tom's Hardware", published_at=T + timedelta(hours=1))
    process_pending_articles(session, now=NOW)
    assert len(stories(session)) == 2


def test_new_report_joins_an_existing_story_on_a_later_run(session):
    src = add_source(session, "ai-news")
    add_article(session, src, title="Anthropic releases Claude agent SDK for developers",
                url="https://a.example/1", publisher="Mint", published_at=T)
    process_pending_articles(session, now=NOW)
    assert len(stories(session)) == 1

    add_article(session, src, title="Anthropic releases Claude Agent SDK for developers worldwide",
                url="https://b.example/2", publisher="Analytics India Magazine",
                published_at=T + timedelta(hours=3))
    report = process_pending_articles(session, now=NOW)
    session.expire_all()
    assert len(stories(session)) == 1
    assert report.joined_existing_stories == 1
    assert stories(session)[0].publisher_count == 2


def test_articles_without_dates_are_never_grouped_with_others(session):
    src = add_source(session, "ai-news")
    add_article(session, src, title="Anthropic releases Claude agent SDK for developers",
                url="https://a.example/1", publisher="Mint", published_at=None)
    add_article(session, src, title="Anthropic releases Claude Agent SDK for developers worldwide",
                url="https://b.example/2", publisher="Reuters", published_at=T)
    process_pending_articles(session, now=NOW)
    assert len(stories(session)) == 2


def test_every_processed_story_has_category_score_and_explanation(session):
    src = add_source(session, "ai-news")
    add_article(session, src, title="Critical CVE found in Kubernetes ingress",
                url="https://a.example/1", publisher="Pub A", published_at=T,
                summary="Security researchers report a remote code execution flaw.")
    process_pending_articles(session, now=NOW)
    story = stories(session)[0]
    assert story.primary_category
    assert story.importance_level in {"CRITICAL", "IMPORTANT", "INTERESTING"}
    assert story.importance_score > 0
    assert '"components"' in story.importance_explanation_json
    assert story.verification_status in {"confirmed", "reported", "rumour", "unverified"}


def test_explicit_event_date_is_kept_separate_from_publication_date(session):
    src = add_source(session, "ai-news")
    add_article(session, src, title="Summit announced for Bengaluru",
                url="https://a.example/1", publisher="Pub A", published_at=T,
                summary="The AI summit is on December 9, 2026 in Bengaluru.")
    process_pending_articles(session, now=NOW)
    story = stories(session)[0]
    assert story.latest_published_at == T
    assert story.event_at == datetime(2026, 12, 8, 18, 30, tzinfo=timezone.utc)
    assert story.event_date_source == "explicit_text"


def test_no_event_date_is_invented_without_explicit_text(session):
    src = add_source(session, "ai-news")
    add_article(session, src, title="Anthropic releases Claude agent SDK",
                url="https://a.example/1", publisher="Pub A", published_at=T,
                summary="The SDK is available now.")
    process_pending_articles(session, now=NOW)
    story = stories(session)[0]
    assert story.event_at is None
    assert story.event_date_source is None


def test_headline_only_story_has_honest_summary(session):
    src = add_source(session, "ai-news")
    add_article(session, src, title="Anthropic releases Claude agent SDK",
                url="https://a.example/1", publisher="Pub A", published_at=T, summary=None)
    process_pending_articles(session, now=NOW)
    story = stories(session)[0]
    assert story.summary_grounded is False
    assert story.summary_method == "headline_only"
    assert story.summary.startswith("Only a headline")


def test_rescoring_lowers_the_level_of_a_story_that_has_gone_stale(session):
    from app.services.stories import rescore_all_stories

    src = add_source(session, "ai-news")
    for i, (publisher, title) in enumerate([
        ("Pub A", "Critical zero-day breach in Kubernetes ingress exploited in the wild"),
        ("Pub B", "Critical zero-day breach in Kubernetes ingress exploited by attackers"),
    ]):
        add_article(session, src, title=title, url=f"https://x.example/{i}", publisher=publisher,
                    published_at=T, summary="Security researchers report remote code execution.")
    process_pending_articles(session, now=NOW)
    fresh = stories(session)[0]
    fresh_score = fresh.importance_score

    rescore_all_stories(session, now=NOW + timedelta(days=5))
    session.expire_all()
    stale = stories(session)[0]
    assert stale.importance_score < fresh_score
    assert "days old" in stale.importance_explanation_json
