from datetime import datetime, timedelta, timezone

from app.processing.similarity import build_facts, is_duplicate, same_event

T0 = datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc)


def facts(i, title, publisher="pub-a", at=T0):
    return build_facts(i, title, publisher, at)


def test_same_event_across_publishers_is_grouped():
    a = facts(1, "Anthropic releases Claude agent SDK for developers", "pub-a")
    b = facts(2, "Anthropic releases Claude Agent SDK for developers worldwide", "pub-b", T0 + timedelta(hours=1))
    match = same_event(a, b)
    assert match.matched, match
    assert match.shared_proper >= 2


def test_same_company_different_event_is_not_grouped():
    sdk = facts(1, "Anthropic releases Claude agent SDK for developers")
    cfo = facts(2, "Anthropic hires former Google executive as CFO", "pub-b", T0 + timedelta(hours=2))
    match = same_event(sdk, cfo)
    assert not match.matched
    assert match.reason in {"low headline overlap", "too few shared content words"}


def test_shared_generic_words_across_rival_companies_are_not_grouped():
    nvidia = facts(1, "NVIDIA unveils new Blackwell GPU for data centers")
    amd = facts(2, "AMD unveils new MI400 GPU for data centers", "pub-b", T0 + timedelta(hours=1))
    match = same_event(nvidia, amd)
    assert not match.matched
    assert match.reason == "fewer than two shared proper nouns"


def test_conflicting_figures_prevent_grouping():
    a = facts(1, "Startup Acme raises 2 billion dollars in Series C round")
    b = facts(2, "Startup Acme raises 5 billion dollars in Series C round", "pub-b", T0 + timedelta(hours=1))
    match = same_event(a, b)
    assert not match.matched
    assert match.reason == "conflicting figures"


def test_missing_publication_date_is_never_grouped():
    a = facts(1, "Anthropic releases Claude agent SDK for developers", at=None)
    b = facts(2, "Anthropic releases Claude Agent SDK for developers worldwide", "pub-b", T0)
    assert same_event(a, b).reason == "missing publication date"


def test_outside_48_hour_window_is_not_grouped():
    a = facts(1, "Anthropic releases Claude agent SDK for developers")
    b = facts(2, "Anthropic releases Claude Agent SDK for developers worldwide", "pub-b", T0 + timedelta(hours=60))
    assert same_event(a, b).reason == "outside 48 hour window"


def test_same_publisher_same_headline_is_duplicate():
    a = facts(1, "Anthropic releases Claude agent SDK", "pub-a")
    b = facts(2, "Anthropic releases Claude agent SDK", "pub-a", T0 + timedelta(hours=3))
    assert is_duplicate(a, b)


def test_different_publisher_same_headline_is_syndication_not_duplicate():
    a = facts(1, "Anthropic releases Claude agent SDK", "pub-a")
    b = facts(2, "Anthropic releases Claude agent SDK", "pub-b", T0 + timedelta(hours=3))
    assert not is_duplicate(a, b)


def test_missing_publisher_never_marks_duplicate():
    a = facts(1, "Anthropic releases Claude agent SDK", None)
    b = facts(2, "Anthropic releases Claude agent SDK", None)
    assert not is_duplicate(a, b)
