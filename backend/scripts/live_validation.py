"""Live validation of the Tech Radar backend against real sources.

Run this on a machine with internet access. It makes real requests to Hacker News,
Google News, arXiv and publisher sites, honours robots.txt, and writes a report.

    export TECH_RADAR_DATABASE_URL=sqlite:///./validation.db
    alembic upgrade head
    python scripts/live_validation.py --runs 2 --gap-seconds 120 --out validation_report

Outputs in --out:
    report.json         every measured number, machine-readable
    report.md           the same, for reading
    grouping_review.md  stories with several reports, plus possible misses, for manual review
    category_review.csv sample of stories with category, keywords and score, for manual labelling
    failures.md         every failed source run and failed or blocked link, with the error

The script reports what it measures. If the network is unavailable, the report says so.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

# Make the backend package importable when this file is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func, select  # noqa: E402

from app.core.logging import configure_logging  # noqa: E402
from app.db.models import Article, CollectionAttempt, Story  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.processing.fetch import PageFetcher  # noqa: E402
from app.processing.similarity import build_facts, jaccard, same_event  # noqa: E402
from app.services.ingest import build_http_client, run_collection  # noqa: E402
from app.services.sources import seed_default_sources  # noqa: E402

log = logging.getLogger("live_validation")


def collect_run(session, client, fetcher, backoff: float) -> list[dict]:
    started = time.monotonic()
    results = run_collection(session, client=client, fetcher=fetcher, backoff_seconds=backoff)
    elapsed = round(time.monotonic() - started, 1)
    return [{
        "source_key": r.source_key, "status": r.status, "items_fetched": r.items_fetched,
        "items_new": r.items_new, "error": r.error, "run_seconds": elapsed,
    } for r in results]


def source_summary(runs: list[list[dict]]) -> dict:
    per_source: dict[str, dict] = {}
    for run_index, results in enumerate(runs, start=1):
        for r in results:
            entry = per_source.setdefault(r["source_key"], {
                "attempts": 0, "successes": 0, "failures": [], "fetched": [], "new_by_run": []})
            entry["attempts"] += 1
            entry["successes"] += r["status"] == "success"
            entry["fetched"].append(r["items_fetched"])
            entry["new_by_run"].append(r["items_new"])
            if r["status"] != "success":
                entry["failures"].append({"run": run_index, "error": r["error"]})
    for entry in per_source.values():
        entry["success_rate"] = round(entry["successes"] / entry["attempts"], 3)
    return per_source


def resolution_summary(session) -> dict:
    rows = session.execute(
        select(Article.resolution_status, Article.resolution_method, func.count(Article.id))
        .group_by(Article.resolution_status, Article.resolution_method)).all()
    by_status = Counter()
    by_method = {}
    for status, method, count in rows:
        by_status[status] += count
        by_method[f"{status}/{method or '-'}"] = count
    samples = session.execute(
        select(Article.url, Article.resolution_status, Article.resolution_error)
        .where(Article.resolution_status.notin_(["resolved", "not_applicable"]))
        .limit(200)).all()
    return {"by_status": dict(by_status), "by_status_and_method": by_method,
            "non_resolved_samples": [{"url": u, "status": s, "error": e} for u, s, e in samples]}


def duplicate_summary(session) -> dict:
    total = session.scalar(select(func.count(Article.id)))
    dup_links = session.scalar(select(func.count(Article.id)).where(Article.duplicate_of_article_id.is_not(None)))
    same_canonical = session.execute(
        select(Article.normalized_url, func.count(Article.id))
        .group_by(Article.normalized_url).having(func.count(Article.id) > 1)).all()
    return {
        "articles_total": total,
        "articles_linked_as_duplicates": dup_links,
        "normalized_url_collisions": len(same_canonical),  # enforced unique by the schema; must be 0
    }


def story_summary(session) -> dict:
    stories = session.scalars(select(Story)).all()
    return {
        "stories": len(stories),
        "by_level": dict(Counter(s.importance_level for s in stories)),
        "by_verification": dict(Counter(s.verification_status for s in stories)),
        "by_category": dict(Counter(s.primary_category for s in stories)),
        "multi_report_stories": sum(1 for s in stories if s.article_count > 1),
        "single_publisher_stories": sum(1 for s in stories if s.publisher_count == 1),
        "articles_without_date": session.scalar(
            select(func.count(Article.id)).where(Article.published_at.is_(None))),
        "stories_with_headline_only_summary": sum(1 for s in stories if s.summary_method == "headline_only"),
    }


def grouping_review(session) -> list[str]:
    """Two kinds of case for a human to check: grouped stories with weak overlap (possible
    false positives), and unrelated stories that share proper nouns (possible misses)."""
    lines = ["# Grouping review", "", f"Generated {datetime.now(timezone.utc).isoformat()}", ""]
    lines += ["## Stories with several reports", ""]
    for story in session.scalars(select(Story).where(Story.article_count > 1).order_by(Story.id)).all():
        lines.append(f"### Story {story.id}: {story.headline}")
        for a in session.scalars(select(Article).where(Article.story_id == story.id)).all():
            tag = " (duplicate)" if a.duplicate_of_article_id else ""
            lines.append(f"- {a.publisher or '?'}{tag}: {a.title}  \n  {a.url}")
        lines.append("")

    lines += ["## Possible misses: unrelated stories sharing 2+ proper nouns", ""]
    leads = session.scalars(select(Story).order_by(Story.id)).all()
    facts = {}
    for s in leads:
        a = session.scalars(select(Article).where(Article.id == s.lead_article_id)).first()
        if a:
            facts[s.id] = build_facts(a.id, a.title, a.publisher_normalized, a.published_at)
    ids = list(facts)
    for i, sid in enumerate(ids):
        for other in ids[i + 1:]:
            a, b = facts[sid], facts[other]
            shared = a.proper & b.proper
            if len(shared) >= 2 and a.published_at and b.published_at:
                match = same_event(a, b)
                lines.append(f"- Story {sid} vs {other}: shared {sorted(shared)} | "
                             f"matched={match.matched} ({match.reason}) | "
                             f"\"{a.title}\" / \"{b.title}\"")
    lines.append("")
    lines += ["## Possible false positives: grouped reports with weak overlap", ""]
    for story in session.scalars(select(Story).where(Story.article_count > 1)).all():
        members = session.scalars(select(Article).where(Article.story_id == story.id,
                                                        Article.duplicate_of_article_id.is_(None))).all()
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                fa = build_facts(a.id, a.title, a.publisher_normalized, a.published_at)
                fb = build_facts(b.id, b.title, b.publisher_normalized, b.published_at)
                score = jaccard(fa.tokens, fb.tokens)
                if score < 0.6:
                    lines.append(f"- Story {story.id}: jaccard {score:.2f} | \"{a.title}\" / \"{b.title}\"")
    return lines


def category_sample(session, path: Path, sample_size: int = 60) -> int:
    stories = session.scalars(select(Story).order_by(Story.id)).all()
    step = max(1, len(stories) // sample_size) if stories else 1
    rows = stories[::step][:sample_size]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["story_id", "headline", "primary_category", "keywords", "importance_level",
                         "importance_score", "verification", "human_category_label", "human_level_label", "notes"])
        for s in rows:
            writer.writerow([s.id, s.headline, s.primary_category, s.keywords_json,
                             s.importance_level, s.importance_score, s.verification_status, "", "", ""])
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=2, help="collection runs, to test duplicates across runs")
    parser.add_argument("--gap-seconds", type=int, default=120, help="pause between runs (arXiv asks for 3s between requests; keep runs spaced)")
    parser.add_argument("--backoff", type=float, default=2.0)
    parser.add_argument("--out", default="validation_report")
    args = parser.parse_args(argv)
    configure_logging()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    session = SessionLocal()
    seed_default_sources(session)
    client = build_http_client()
    fetcher = PageFetcher(client)
    started_at = datetime.now(timezone.utc).isoformat()

    runs = []
    for i in range(args.runs):
        if i:
            time.sleep(args.gap_seconds)
        runs.append(collect_run(session, client, fetcher, args.backoff))
        log.info("run_complete", extra={"run": i + 1})

    report = {
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "runs": args.runs,
        "sources": source_summary(runs),
        "raw_runs": runs,
        "resolution": resolution_summary(session),
        "robots": dict(fetcher.robots.stats),
        "page_fetches": dict(fetcher.stats),
        "duplicates": duplicate_summary(session),
        "stories": story_summary(session),
        "failed_collection_attempts": [
            {"source": a.source_key, "started_at": a.started_at.isoformat(), "error": a.error}
            for a in session.scalars(select(CollectionAttempt).where(CollectionAttempt.status == "failed")).all()
        ],
    }
    report["network_reachable"] = any(
        r["status"] == "success" for run in runs for r in run)
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    md = ["# Live validation report", "", f"Started {started_at}", ""]
    if not report["network_reachable"]:
        md += ["**No source returned data in any run. Nothing below is a live measurement.**", ""]
    md += ["## Source success", "", "| source | attempts | success rate | items fetched per run | new items per run |",
           "|---|---|---|---|---|"]
    for key, s in report["sources"].items():
        md.append(f"| {key} | {s['attempts']} | {s['success_rate']} | {s['fetched']} | {s['new_by_run']} |")
    md += ["", "## Link resolution", "", f"`{json.dumps(report['resolution']['by_status'])}`", "",
           "## robots.txt decisions", "", f"`{json.dumps(report['robots'])}`", "",
           "## Duplicates", "", f"`{json.dumps(report['duplicates'])}`", "",
           "## Stories", "", f"`{json.dumps(report['stories'])}`", ""]
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")

    (out / "grouping_review.md").write_text("\n".join(grouping_review(session)), encoding="utf-8")
    sampled = category_sample(session, out / "category_review.csv")

    failures = ["# Failures", ""]
    for run_index, run in enumerate(runs, start=1):
        for r in run:
            if r["status"] != "success":
                failures.append(f"- run {run_index} `{r['source_key']}`: {r['error']}")
    failures += ["", "## Non-resolved links", ""]
    for sample in report["resolution"]["non_resolved_samples"]:
        failures.append(f"- {sample['status']}: {sample['error']}  \n  {sample['url']}")
    (out / "failures.md").write_text("\n".join(failures), encoding="utf-8")

    session.close()
    client.close()
    print(f"report written to {out}/ (category sample: {sampled} stories)")
    return 0 if report["network_reachable"] else 2


if __name__ == "__main__":
    sys.exit(main())
