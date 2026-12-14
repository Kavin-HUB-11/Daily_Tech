from datetime import datetime, timezone

from app.processing.dates import extract_explicit_event_date, parse_feed_date, to_display_zone
from app.processing.normalize import normalize_publisher, normalize_url


def test_tracking_parameters_are_removed_and_order_is_stable():
    a = normalize_url("https://example.com/a?utm_medium=x&fbclid=abc&z=1&b=2")
    b = normalize_url("https://example.com/a?b=2&z=1&gclid=q&utm_source=y")
    assert a == b == "https://example.com/a?b=2&z=1"


def test_scheme_host_case_and_www_are_normalised():
    assert normalize_url("HTTP://WWW.Example.COM/Path/") == "http://example.com/Path"


def test_fragments_and_default_ports_are_dropped():
    assert normalize_url("https://example.com:443/x#section") == "https://example.com/x"


def test_publisher_normalisation():
    assert normalize_publisher("The Economic Times") == "economic times"
    assert normalize_publisher("www.livemint.com") == "livemint com"
    assert normalize_publisher("  ") is None
    assert normalize_publisher(None) is None


def test_feed_dates_parse_to_utc_from_rfc2822_and_iso():
    rfc = parse_feed_date("Sat, 05 Dec 2026 14:00:00 +0530")
    iso = parse_feed_date("2026-12-05T08:30:00Z")
    assert rfc == datetime(2026, 12, 5, 8, 30, tzinfo=timezone.utc)
    assert iso == datetime(2026, 12, 5, 8, 30, tzinfo=timezone.utc)
    assert rfc.tzinfo == timezone.utc


def test_naive_or_invalid_dates_are_not_guessed():
    assert parse_feed_date("2026-12-05T08:30:00") is None  # no zone: refuse to guess
    assert parse_feed_date("last tuesday") is None
    assert parse_feed_date("") is None
    assert parse_feed_date(None) is None


def test_display_conversion_uses_asia_kolkata():
    local = to_display_zone(datetime(2026, 12, 5, 8, 30, tzinfo=timezone.utc))
    assert local.hour == 14 and local.minute == 0
    assert local.utcoffset().total_seconds() == 5.5 * 3600


def test_event_date_only_from_explicit_text():
    event = extract_explicit_event_date("The summit opens on December 9, 2026 in Bengaluru.")
    assert event == datetime(2026, 12, 8, 18, 30, tzinfo=timezone.utc)  # midnight IST, stored as UTC
    assert extract_explicit_event_date("The launch was announced this week.") is None
    assert extract_explicit_event_date("Expected in December.") is None  # no year, no event date
    assert extract_explicit_event_date("Released on 5 December 2026") is None  # not the 'on <date>' form
