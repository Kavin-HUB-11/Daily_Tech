from app.processing.classify import RuleBasedClassifier, detect_companies
from app.processing.taxonomy import CATEGORIES
from app.processing.verification import article_signal, story_verification

clf = RuleBasedClassifier()


def test_all_fifteen_categories_are_defined():
    assert len(CATEGORIES) == 15
    assert len(set(CATEGORIES)) == 15


def test_ai_story_gets_ai_primary_and_keywords():
    c = clf.classify("OpenAI launches new agent platform for LLM developers", None, [])
    assert c.primary == "Artificial Intelligence and Generative AI"
    assert "agent" in c.keywords or "llm" in c.keywords
    assert c.method == "keyword_rules_v1"


def test_multiple_relevant_categories_are_all_returned_with_primary_first():
    c = clf.classify("Critical CVE found in Kubernetes ingress used by AWS customers", None, [])
    assert c.primary == "Cybersecurity"
    assert "DevOps and Infrastructure" in c.categories
    assert c.categories[0] == c.primary


def test_word_boundaries_stop_false_matches():
    c = clf.classify("A meta-analysis of biology papers", None, [])
    assert "Big Tech Companies and Startups" not in c.categories
    assert "Meta" not in c.companies


def test_fallback_uses_source_category_when_no_rule_fires():
    c = clf.classify("Quarterly update published", None, ["Hardware and Semiconductors"])
    assert c.primary == "Hardware and Semiconductors"
    assert c.method == "source_hint"
    assert c.strength == 0.0


def test_default_category_when_nothing_is_known():
    c = clf.classify("Quarterly update published", None, [])
    assert c.primary == "Big Tech Companies and Startups"
    assert c.method == "default"


def test_every_story_gets_a_category_even_with_unknown_source_category():
    c = clf.classify("Some headline", None, ["Not A Real Category"])
    assert c.primary in CATEGORIES


def test_company_detection_is_boundary_aware():
    assert detect_companies("Anthropic and NVIDIA sign deal") == ("Anthropic", "NVIDIA")
    assert detect_companies("Metaverse hype grows") == ()


def test_rumour_wording_is_detected_and_not_treated_as_announcement():
    assert article_signal("Reportedly OpenAI to launch a device", None) == "rumour"
    assert article_signal("Sources say Apple is in talks to buy a startup", None) == "rumour"
    assert article_signal("OpenAI announces a new device", None) == "confirmed"
    assert article_signal("Weather report for Mumbai", None) == "neutral"


def test_story_verification_rules():
    assert story_verification([("rumour", 0.9), ("confirmed", 0.9)], 2) == "rumour"
    assert story_verification([("confirmed", 0.9)], 1) == "confirmed"
    assert story_verification([("confirmed", 0.7)], 1) == "reported"
    assert story_verification([("confirmed", 0.7), ("neutral", 0.7)], 2) == "confirmed"
    assert story_verification([("neutral", 0.4)], 1) == "unverified"
    assert story_verification([], 0) == "unverified"


def test_executive_appointment_is_corporate_news_not_ai():
    # Found in live-style review: a company name alone was filing an executive hire under AI.
    c = clf.classify("Anthropic hires former Google executive as CFO", "Anthropic named a new chief financial officer.", [])
    assert c.primary == "Big Tech Companies and Startups"
    assert "Artificial Intelligence and Generative AI" in c.categories  # the company name still counts
    assert c.scores["Big Tech Companies and Startups"] > c.scores["Artificial Intelligence and Generative AI"]


def test_product_launch_by_the_same_company_stays_ai():
    c = clf.classify("Anthropic releases Claude agent SDK for developers", None, [])
    assert c.primary == "Artificial Intelligence and Generative AI"
