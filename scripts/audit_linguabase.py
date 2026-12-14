"""
WordQuest Linguabase vocabulary audit.

Purpose:
    Inspect real vocabulary candidates before importing them into WordQuest.

Features:
    - Loads the five Linguabase datasets.
    - Applies the same eligibility filters as the importer.
    - Groups candidate words by WordQuest category.
    - Displays definitions, clues and quality scores.
    - Does not modify the database.

Usage:
    PYTHONPATH=. python scripts/audit_linguabase.py

    PYTHONPATH=. python scripts/audit_linguabase.py --limit 10000

    PYTHONPATH=. python scripts/audit_linguabase.py \
        --limit 20000 --cache-dir data/linguabase
"""

import argparse
from collections import defaultdict
from pathlib import Path

from scripts.import_linguabase import (
    load_source_tables,
    build_candidates,
)


SAMPLE_CATEGORIES = [
    "Investments",
    "Finance",
    "Business",
    "Nature",
    "History",
    "Education",
]

SAMPLES_PER_CATEGORY = 25


def parse_args():
    """Parse audit options without changing the importer's settings."""

    parser = argparse.ArgumentParser(
        description="Audit Linguabase vocabulary candidates."
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=10000,
        help="Maximum eligible candidates to inspect. Use 0 for unlimited.",
    )

    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path("data/linguabase"),
        help="Directory containing Linguabase source archives.",
    )

    return parser.parse_args()


def main():
    """
    Load candidate vocabulary and display representative samples.

    This function only reads source datasets and the importer's filtering
    logic. It does not create, update or delete database records.
    """

    args = parse_args()

    print("Loading Linguabase datasets...")

    vocabulary, scores, definitions, clues, topic_membership = (
        load_source_tables(args.cache_dir)
    )

    print("\nBuilding eligible candidates...")

    candidates = build_candidates(
        vocabulary=vocabulary,
        scores=scores,
        definitions=definitions,
        clues=clues,
        topic_membership=topic_membership,
        limit=args.limit,
    )

    grouped = defaultdict(list)

    for candidate in candidates:
        for category in candidate["categories"]:
            if category in SAMPLE_CATEGORIES:
                grouped[category].append(candidate)

    print("\n========== WORDQUEST VOCABULARY AUDIT ==========")
    print(f"Candidates inspected: {len(candidates)}")

    for category in SAMPLE_CATEGORIES:

        words = grouped[category]

        print("\n")
        print("=" * 55)
        print(category.upper())
        print("=" * 55)

        print(f"Eligible category assignments: {len(words)}")

        for index, candidate in enumerate(
            words[:SAMPLES_PER_CATEGORY],
            start=1,
        ):

            print(f"\n{index}. {candidate['word']}")

            print(
                f"   Definition: "
                f"{candidate.get('definition') or 'N/A'}"
            )

            print(
                f"   Clue: "
                f"{candidate.get('clue') or 'N/A'}"
            )

            print(
                f"   Difficulty: "
                f"{candidate.get('difficulty')}"
            )

            print(
                f"   Game suitability: "
                f"{candidate.get('game_suitability')}"
            )

            print(
                f"   Kid appropriate: "
                f"{candidate.get('kid_appropriate')}"
            )

            print(
                f"   Content rating: "
                f"{candidate.get('content_rating')}"
            )

            print(
                f"   Sensitivity: "
                f"{candidate.get('sensitivity')}"
            )

    print("\n========== AUDIT COMPLETE ==========")
    print("This was a read-only vocabulary audit.")
    print("No database records were changed.")


if __name__ == "__main__":
    main()
