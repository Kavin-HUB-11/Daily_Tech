from app.processing.normalize import (
    clean_text,
    normalize_url,
    split_publisher_suffix_fallback,
    strip_publisher_suffix,
    truncate,
)


def test_normalize_strips_tracking_and_fragments():
    a = normalize_url("HTTPS://WWW.Example.com:443/news/story/?utm_source=x&b=2&a=1#top")
    b = normalize_url("https://example.com/news/story?a=1&b=2")
    assert a == b == "https://example.com/news/story?a=1&b=2"


def test_normalize_keeps_root_path_and_non_default_port():
    assert normalize_url("https://example.com") == "https://example.com/"
    assert normalize_url("http://example.com:8080/x/") == "http://example.com:8080/x"


def test_strip_publisher_suffix_is_exact_match_only():
    assert strip_publisher_suffix("Big news - The Verge", "The Verge") == ("Big news", "The Verge")
    # Publisher name does not match: title must be left untouched.
    assert strip_publisher_suffix("Big news - The Verge", "Wired") == ("Big news - The Verge", None)


def test_fallback_split_is_strict():
    assert split_publisher_suffix_fallback("Chip launch - Mint") == ("Chip launch", "Mint")
    # Four-word tail looks like a sentence, not a publisher: do not split.
    title = "Why the agent - and the model - failed in production today"
    assert split_publisher_suffix_fallback(title) == (title, None)


def test_clean_text_unescapes_and_strips_tags():
    assert clean_text("<b>AI &amp; ML</b>   news") == "AI & ML news"
    assert clean_text("   ") is None


def test_truncate_adds_ellipsis():
    assert truncate("abcdef", 4) == "abc…"
    assert truncate("abc", 4) == "abc"
