"""Import curated Linguabase vocabulary into WordQuest.

This command-line importer joins Linguabase's core vocabulary, quality scores,
definitions, clues and curated topic memberships. It filters the source down to
single English A-Z words that fit WordQuest's current 3–16 character generator.

Safety and data-integrity rules
-------------------------------
* Default execution is a dry run; it does not change the database.
* ``--write`` is required before any database inserts are made.
* New words remain unapproved unless ``--approve`` is also supplied.
* Existing words are never overwritten. Missing category links may be added.
* Every imported word retains Linguabase source/version/licence metadata.
* Topic labels discover possible category memberships; word definitions and
  clues are then checked independently for each proposed category.
* Only STRONG word-level category assignments can be written to the database.
  REVIEW and REJECT decisions are preserved in a CSV audit report.
* Subcategories are discovered from the live WordQuest database. A subcategory
  is assigned only when its existing name/slug has a sufficiently strong match
  to a Linguabase topic label. No subcategory names are invented.
* The legacy ``words.category_id`` column remains populated with one primary
  category. Additional category memberships are stored in ``word_categories``.

The source archives are cached in ``data/linguabase``. The importer can use
already-downloaded root-level cache files and downloads any missing archive.
It is intended to run locally, not as a public API endpoint.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.content import Category, Subcategory, Word, WordCategory, new_id
from app.services.puzzle_generator import normalise_word


# ---------------------------------------------------------------------------
# Dataset provenance and source locations
# ---------------------------------------------------------------------------

DATASET_VERSION = "v1.1"
DATASET_LICENSE = "CC0-1.0"
DATASET_SOURCE = "Linguabase"
DATASET_BASE_URL = (
    "https://huggingface.co/datasets/linguabase/linguabase/resolve/main/"
)
DATASET_PAGE_URL = "https://huggingface.co/datasets/linguabase/linguabase"

# The remote paths reflect the Linguabase repository layout. The cache names
# are deliberately flat because the user's downloaded files are stored
# directly in data/linguabase (including categories.full.tsv.gz).
REMOTE_FILES = {
    "vocabulary": "vocabulary/vocabulary.core.tsv.gz",
    "scores": "scores_labels/scores_labels.core.tsv.gz",
    "definitions": "definitions/definitions.core.tsv.gz",
    "clues": "clues/clues.core.tsv.gz",
    "categories": "categories/categories.full.tsv.gz",
}
CACHE_FILES = {
    "vocabulary": "vocabulary.core.tsv.gz",
    "scores": "scores_labels.core.tsv.gz",
    "definitions": "definitions.core.tsv.gz",
    "clues": "clues.core.tsv.gz",
    "categories": "categories.full.tsv.gz",
}

# Each expression is applied to a complete Linguabase topic label. Word
# boundaries and specific phrases avoid broad substring errors such as
# "tax" matching "taxa", "bond" matching "bondage", or "sport" matching
# unrelated words. Some legitimate topics can belong to more than one domain.
#
# These rules are intentionally conservative. Unmatched topics are omitted
# rather than force-classified. Review the dry-run counts before importing.
TOPIC_PATTERNS: dict[str, tuple[str, ...]] = {
    "Agriculture": (
        r"\bagricultur(?:e|al|ist|ists)?\b",
        r"\bfarm(?:ing|er|ers|s)?\b",
        r"\bcrop(?:s|ping)?\b",
        r"\blivestock\b",
        r"\bcattle\b",
        r"\bdairy\b",
        r"\bharvest(?:ing)?\b",
        r"\bsoil(?:s)?\b",
        r"\birrigation\b",
        r"\bhorticultur(?:e|al)\b",
        r"\baquaculture\b",
        r"\bbeekeeping\b",
        r"\bforestry\b",
        r"\bpasture(?:s)?\b",
        r"\bcultivation\b",
    ),
    "Nature": (
        r"\bnature\b",
        r"\bwildlife\b",
        r"\banimals?\b",
        r"\bmammals?\b",
        r"\bbirds?\b",
        r"\breptiles?\b",
        r"\bamphibians?\b",
        r"\bfish(?:es)?\b",
        r"\binsects?\b",
        r"\bplants?\b",
        r"\bflowers?\b",
        r"\btrees?\b",
        r"\bforests?\b",
        r"\boceans?\b",
        r"\bmarine life\b",
        r"\becosystems?\b",
        r"\bweather\b",
        r"\bhabitats?\b",
        r"\bbotany\b",
        r"\bflora\b",
        r"\bfauna\b",
        r"\bfungi?\b",
        r"\benvironment(?:al)?\b",
        r"\bspecies\b",
    ),
    "Science": (
        r"\bscience(?:s)?\b",
        r"\bscientific\b",
        r"\bbiology\b",
        r"\bbiological\b",
        r"\bchemistry\b",
        r"\bchemical(?:s)?\b",
        r"\bphysics\b",
        r"\bphysical science\b",
        r"\bastronomy\b",
        r"\bastrophysics\b",
        r"\bgeology\b",
        r"\bgeological\b",
        r"\blaborator(?:y|ies)\b",
        r"\bscientists?\b",
        r"\bmathematics\b",
        r"\bmathematical\b",
        r"\bphysics\b",
        r"\batomic physics\b",
        r"\bmolecules?\b",
        r"\batoms?\b",
        r"\bevolution\b",
        r"\bscientific research\b",
    ),
    "Sports": (
        r"\bsports?\b",
        r"\brugby\b",
        r"\bfootball\b",
        r"\bsoccer\b",
        r"\bcricket\b",
        r"\btennis\b",
        r"\bhockey\b",
        r"\bathletics\b",
        r"\bswimming\b",
        r"\bcycling\b",
        r"\bbasketball\b",
        r"\bbaseball\b",
        r"\bvolleyball\b",
        r"\bgolf\b",
        r"\bboxing\b",
        r"\bolympics?\b",
        r"\bteam sports?\b",
        r"\bathletic competitions?\b",
        r"\bsporting events?\b",
    ),
    "Technology": (
        r"\btechnology\b",
        r"\btechnological\b",
        r"\bcomputers?\b",
        r"\bcomputing\b",
        r"\bsoftware\b",
        r"\bhardware\b",
        r"\binternet\b",
        r"\bprogramming\b",
        r"\bcoding\b",
        r"\brobots?\b",
        r"\brobotics\b",
        r"\bdigital\b",
        r"\belectronics?\b",
        r"\bcyber(?:security)?\b",
        r"\bdatabases?\b",
        r"\bcomputer networks?\b",
        r"\bartificial intelligence\b",
        r"\bmachine learning\b",
        r"\bweb development\b",
        r"\b3d software\b",
        r"\bcomputer architecture\b",
    ),
    "Education": (
        r"\beducation(?:al)?\b",
        r"\bacademic(?:s)?\b",
        r"\bschools?\b",
        r"\buniversit(?:y|ies)\b",
        r"\bcolleges?\b",
        r"\blearning\b",
        r"\bteaching\b",
        r"\bteachers?\b",
        r"\bstudents?\b",
        r"\bcurricul(?:um|a)\b",
        r"\bclassrooms?\b",
        r"\bpedagog(?:y|ical)\b",
        r"\bexaminations?\b",
        r"\bassessments?\b",
        r"\bacademic degrees?\b",
        r"\bacademic fields?\b",
    ),
    "Finance": (
        r"\bfinance\b",
        r"\bfinancial\b",
        r"\baccounting\b",
        r"\baccountant(?:s)?\b",
        r"\bbanking\b",
        r"\bbank(?:s)?\b",
        r"\bmoney\b",
        r"\bcurrenc(?:y|ies)\b",
        r"\btax(?:es|ation|able)?\b",
        r"\bdebt\b",
        r"\bcredit\b",
        r"\bpayments?\b",
        r"\bbudget(?:s|ing)?\b",
        r"\bloans?\b",
        r"\binsurance\b",
        r"\bmonetary\b",
        r"\bfiscal\b",
        r"\bpayroll\b",
        r"\bbalance of payments\b",
        r"\basset finance\b",
    ),
    "Investments": (
        r"\binvestments?\b",
        r"\binvesting\b",
        r"\binvestors?\b",
        r"\bstock markets?\b",
        r"\bstocks?\b",
        r"\bshares?\b",
        r"\bportfolios?\b",
        r"\bdividends?\b",
        r"\bsecurities\b",
        r"\bmutual funds?\b",
        r"\bexchange.traded funds?\b",
        r"\bequity markets?\b",
        r"\bequity investments?\b",
        r"\bgovernment bonds?\b",
        r"\bcorporate bonds?\b",
        r"\bbond markets?\b",
        r"\bbond funds?\b",
        r"\bbond yields?\b",
        r"\bbond trading\b",
        r"\bbond strategies\b",
        r"\bcapital gains\b",
    ),
    "Geography": (
        r"\bgeograph(?:y|ic|ical|ers?)\b",
        r"\bcities\b",
        r"\bcity\b",
        r"\bcountries\b",
        r"\bcountry\b",
        r"\bcontinents?\b",
        r"\bcapitals?\b",
        r"\brivers?\b",
        r"\bmountains?\b",
        r"\bgeographic(?:al)?\b",
        r"\bcountrysides?\b",
        r"\bregions?\b",
        r"\bdeserts?\b",
        r"\bislands?\b",
        r"\bvolcanoes?\b",
        r"\blakes?\b",
        r"\bwaterfalls?\b",
        r"\bgeopolitics?\b",
    ),
    "History": (
        r"\bhistor(?:y|ical|ically|ian|ians)\b",
        r"\bancient history\b",
        r"\bprehistory\b",
        r"\bmedieval\b",
        r"\bcivilizations?\b",
        r"\bempires?\b",
        r"\brevolutions?\b",
        r"\bwars?\b",
        r"\bwarfare\b",
        r"\bcentury history\b",
        r"\bhistorical events?\b",
        r"\bhistorical periods?\b",
        r"\bcolonial history\b",
    ),
    "Business": (
        r"\bbusiness(?:es)?\b",
        r"\bcommerce\b",
        r"\bcommercial\b",
        r"\bmarketing\b",
        r"\bentrepreneurs?\b",
        r"\bcorporate\b",
        r"\bcompanies\b",
        r"\bcompany\b",
        r"\bindustr(?:y|ies)\b",
        r"\bretail\b",
        r"\bstartups?\b",
        r"\benterprises?\b",
        r"\bagribusiness\b",
        r"\bmanagement\b",
        r"\bbranch management\b",
        r"\basset management\b",
        r"\btrade\b",
        r"\btrading businesses?\b",
    ),
    "Health & Medicine": (
        r"\bhealth\b",
        r"\bhealthcare\b",
        r"\bmedical\b",
        r"\bmedicine\b",
        r"\bdiseases?\b",
        r"\banatomy\b",
        r"\bhospitals?\b",
        r"\bdoctors?\b",
        r"\bclinical\b",
        r"\bdiagnos(?:is|es|tic)\b",
        r"\btherap(?:y|ies|eutic)\b",
        r"\bpharmaceuticals?\b",
        r"\bbiomedicine\b",
        r"\bhealthcare systems?\b",
        r"\bnutrition\b",
        r"\bpublic health\b",
    ),
}

COMPILED_TOPIC_PATTERNS = {
    category: tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)
    for category, patterns in TOPIC_PATTERNS.items()
}

WORD_PATTERN = re.compile(r"^[A-Za-z]+$")
TOKEN_PATTERN = re.compile(r"[a-z0-9]+")
SUBCATEGORY_STOP_WORDS = {
    "and", "the", "for", "with", "from", "into", "about", "other",
    "general", "basic", "introduction", "related", "topics", "topic",
    "words", "word", "terms", "term", "types", "type", "study",
}
SUBCATEGORY_GENERIC_TOKENS = {
    "agriculture", "nature", "science", "sport", "sports", "technology",
    "education", "finance", "investment", "investments", "geography",
    "history", "business", "health", "medicine",
}


# ---------------------------------------------------------------------------
# Command-line configuration and source-file handling
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    """Parse safe import options.

    Returns:
        Namespace containing write/approval flags, candidate limit and cache
        directory. The default mode is always a dry run.
    """
    parser = argparse.ArgumentParser(
        description="Preview or import filtered Linguabase vocabulary into WordQuest."
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Insert new words and missing category links. Default: dry run.",
    )
    parser.add_argument(
        "--approve",
        action="store_true",
        help="Approve newly inserted words. Requires --write.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10000,
        help="Maximum eligible vocabulary candidates (default: 10000; 0 means unlimited).",
    )
    parser.add_argument(
        "--cache-dir",
        default="data/linguabase",
        help="Directory containing downloaded Linguabase .tsv.gz files.",
    )
    parser.add_argument(
        "--audit-file",
        default="data/linguabase/wordquest_classification_audit.csv",
        help=(
            "CSV path for every proposed word/category decision, including "
            "strong, review and rejected assignments."
        ),
    )
    args = parser.parse_args()

    if args.approve and not args.write:
        parser.error("--approve requires --write")
    if args.limit < 0:
        parser.error("--limit cannot be negative")
    return args


def download_if_missing(key: str, cache_dir: Path) -> Path:
    """Return a cached source archive, downloading it if it is absent.

    Existing root-level cache files are reused. A download is streamed to a
    temporary ``.part`` file and gzip-tested before being renamed into place,
    so an interrupted or invalid download is not mistaken for a valid dataset.

    Args:
        key: Logical source table name from REMOTE_FILES/CACHE_FILES.
        cache_dir: Local dataset cache directory.

    Returns:
        Path to the verified gzip-compressed TSV file.

    Raises:
        KeyError: If ``key`` is not a configured source table.
        OSError/URLError: If the file cannot be downloaded or written.
        gzip.BadGzipFile: If the downloaded archive is invalid.
    """
    if key not in REMOTE_FILES or key not in CACHE_FILES:
        raise KeyError(f"Unknown Linguabase source table: {key}")

    destination = cache_dir / CACHE_FILES[key]
    destination.parent.mkdir(parents=True, exist_ok=True)

    if destination.exists() and destination.stat().st_size > 0:
        return destination

    url = DATASET_BASE_URL + REMOTE_FILES[key]
    temporary = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "WordQuest-vocabulary-import/1.1"},
    )

    print(f"Downloading {key}: {url}")
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            with temporary.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)

        # Read through the gzip stream to detect truncated/corrupt downloads.
        with gzip.open(temporary, "rt", encoding="utf-8-sig") as compressed:
            compressed.read(1)

        temporary.replace(destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    return destination


def read_tsv(path: Path) -> Iterable[dict[str, str]]:
    """Stream a gzip-compressed UTF-8 TSV file as dictionaries.

    ``csv.DictReader`` is used because TSV files may contain quoted fields with
    commas. This is important for category membership columns, which contain
    comma-separated word lists inside a single TSV cell.

    Args:
        path: Path to the compressed TSV archive.

    Yields:
        One dictionary per row, with whitespace-trimmed string values.

    Raises:
        ValueError: If the TSV file does not contain a header row.
    """
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, delimiter="\t")
        if not reader.fieldnames:
            raise ValueError(f"The source file has no TSV header: {path}")

        for row in reader:
            yield {
                str(key).strip(): (value or "").strip()
                for key, value in row.items()
                if key is not None
            }


# ---------------------------------------------------------------------------
# Safe conversion helpers for imperfect source metadata
# ---------------------------------------------------------------------------

def as_bool(value: str) -> bool:
    """Convert a common textual boolean representation to ``bool``."""
    return value.strip().casefold() in {"1", "true", "yes", "y"}


def as_int(value: str) -> int | None:
    """Convert a numeric source field to int, or return None when unavailable."""
    try:
        return int(float(value)) if value.strip() else None
    except (TypeError, ValueError):
        return None


def as_float(value: str) -> float | None:
    """Convert a numeric source field to float, or return None when unavailable."""
    try:
        return float(value) if value.strip() else None
    except (TypeError, ValueError):
        return None


def split_member_list(value: str) -> list[str]:
    """Parse a comma-separated Linguabase member list safely.

    The category table stores lists such as ``word one, word two`` in one TSV
    cell. The CSV parser respects quoted commas if any occur in a member value.
    The later A-Z word filter excludes phrases and punctuation for this
    particular WordQuest generator.

    Args:
        value: One members_core or members_loose cell.

    Returns:
        A list of trimmed member strings.
    """
    if not value.strip():
        return []
    try:
        return [part.strip() for part in next(csv.reader([value], skipinitialspace=True)) if part.strip()]
    except (csv.Error, StopIteration):
        # A malformed list should not stop the entire import. Treat it as one
        # value; WORD_PATTERN will safely reject unsuitable phrases later.
        return [value.strip()]


# ---------------------------------------------------------------------------
# Topic classification and membership construction
# ---------------------------------------------------------------------------

def classify_topic(topic_name: str) -> set[str]:
    """Classify a Linguabase topic label into WordQuest subject categories.

    Each configured expression is evaluated against the topic label as a
    complete phrase. This is more precise than broad substring matching.
    A topic can map to multiple categories when it genuinely crosses domains.

    Args:
        topic_name: Label from Linguabase's ``categories.full.tsv.gz`` table.

    Returns:
        Set of matching WordQuest category names. An empty set means the topic
        is intentionally left unclassified.
    """
    label = re.sub(r"[_-]+", " ", topic_name).strip()
    return {
        category
        for category, patterns in COMPILED_TOPIC_PATTERNS.items()
        if any(pattern.search(label) for pattern in patterns)
    }


def build_topic_membership(
    rows: Iterable[dict[str, str]],
) -> dict[str, dict[str, set[str]]]:
    """Build a word-to-category-to-topic mapping from curated topic members.

    The tighter ``members_core`` list is preferred. ``members_loose`` is used
    only when a topic has no core members. Each member is normalised using the
    same A-Z normaliser as the puzzle generator.

    The returned structure retains the topic labels as well as the category
    names. Retaining labels allows the database import stage to compare them
    against the actual subcategories currently configured in WordQuest.

    Args:
        rows: Stream of Linguabase category table records.

    Returns:
        Mapping shaped like:
        ``{"PHYSICS": {"Science": {"physics", "physical science"}}}``.
    """
    membership: dict[str, dict[str, set[str]]] = {}

    for row in rows:
        topic = row.get("category", "").strip()
        target_categories = classify_topic(topic)
        if not target_categories:
            continue

        member_text = row.get("members_core") or row.get("members_loose") or ""
        for candidate in split_member_list(member_text):
            if not WORD_PATTERN.fullmatch(candidate):
                continue

            try:
                normalised = normalise_word(candidate)
            except ValueError:
                continue

            per_category = membership.setdefault(normalised, {})
            for category in target_categories:
                per_category.setdefault(category, set()).add(topic)

    return membership


def choose_clue(row: dict[str, str] | None) -> str | None:
    """Select the most useful concise clue available for one vocabulary word.

    Preference order is category hint, synonym, definition clue, then short
    word/letter clues. Empty values and Linguabase's ``n/a`` marker are ignored.

    Args:
        row: Main clue record for the word, or None if no clue exists.

    Returns:
        A cleaned clue string, or None when no usable clue is available.
    """
    if not row:
        return None

    for column in ("clue_CAT", "clue_SYN", "clue_DEF", "clue_W1", "clue_L1"):
        value = row.get(column, "").strip()
        if value and value.casefold() not in {"n/a", "na", "none"}:
            return value.rstrip("* ").strip()

    return None


# ---------------------------------------------------------------------------
# Dataset loading and candidate filtering
# ---------------------------------------------------------------------------

def load_source_tables(
    cache_dir: Path,
) -> tuple[
    list[dict[str, str]],
    dict[str, dict[str, str]],
    dict[str, str],
    dict[str, dict[str, str]],
    dict[str, dict[str, set[str]]],
]:
    """Load and join the five selected Linguabase source tables.

    Vocabulary rows remain a list because they form the primary iteration
    sequence. Scores, definitions and clues are indexed by case-folded
    headword, avoiding repeated full-table scans for every candidate.

    Args:
        cache_dir: Directory used for existing or newly downloaded archives.

    Returns:
        A tuple containing vocabulary rows, score index, definition index,
        clue index and curated topic-membership index.
    """
    paths = {
        key: download_if_missing(key, cache_dir)
        for key in REMOTE_FILES
    }

    print("Reading Linguabase vocabulary table...")
    vocabulary = list(read_tsv(paths["vocabulary"]))

    print("Indexing quality scores...")
    scores = {
        row.get("word", "").casefold(): row
        for row in read_tsv(paths["scores"])
        if row.get("word")
    }

    print("Indexing definitions...")
    definitions = {
        row.get("word", "").casefold(): row.get("definition", "")
        for row in read_tsv(paths["definitions"])
        if row.get("word")
    }

    print("Indexing clues...")
    clues: dict[str, dict[str, str]] = {}
    for row in read_tsv(paths["clues"]):
        word_key = row.get("word", "").casefold()
        meaning = row.get("meaning", "main").strip().casefold()

        # Prefer the main sense. If no main sense exists, retain the first
        # available clue row as a fallback.
        if word_key and (meaning == "main" or word_key not in clues):
            clues[word_key] = row

    print("Building curated topic membership...")
    topic_membership = build_topic_membership(read_tsv(paths["categories"]))

    return vocabulary, scores, definitions, clues, topic_membership



# ---------------------------------------------------------------------------
# Word-level category relevance checks
# ---------------------------------------------------------------------------

# Topic labels are useful for discovering possible categories, but they are
# not sufficient evidence that every member word belongs to that category.
# These dictionaries therefore inspect the actual definition and clue.
#
# "strong" phrases are relatively distinctive domain indicators. "support"
# phrases are weaker indicators that require multiple matches before a word
# can be automatically accepted. Deliberately generic terms (for example
# "stock", "bank", "trade", "life", "management" and "capital") are not
# strong indicators on their own.
CATEGORY_RELEVANCE_RULES: dict[str, dict[str, tuple[str, ...]]] = {
    "Agriculture": {
        "strong": (
            "agriculture", "agricultural", "crop rotation", "crop yield",
            "livestock", "animal husbandry", "irrigation", "harvesting",
            "cultivation", "horticulture", "aquaculture", "poultry farming",
            "dairy farming", "soil fertility", "farm equipment",
        ),
        "support": (
            "farm", "farmer", "crop", "cattle", "dairy", "harvest", "soil",
            "orchard", "pasture", "seed", "fertilizer", "plough", "tractor",
            "livestock", "poultry", "irrigation",
        ),
    },
    "Nature": {
        "strong": (
            "wildlife", "ecosystem", "natural habitat", "animal species",
            "plant species", "food chain", "biodiversity", "photosynthesis",
            "pollination", "mammal", "reptile", "amphibian", "bird species",
            "marine life", "flora", "fauna",
        ),
        "support": (
            "animal", "plant", "bird", "tree", "flower", "forest", "ocean",
            "river", "insect", "species", "habitat", "wild", "fungus",
            "organism", "environment", "nature",
        ),
    },
    "Science": {
        "strong": (
            "scientific method", "chemical reaction", "atomic structure",
            "molecular structure", "force and motion", "cell biology",
            "genetics", "periodic table", "astronomy", "astrophysics",
            "thermodynamics", "electromagnetism", "laboratory experiment",
            "scientific research",
        ),
        "support": (
            "science", "scientific", "biology", "chemical", "chemistry",
            "physics", "atom", "molecule", "cell", "energy", "experiment",
            "organism", "evolution", "geology", "laboratory",
        ),
    },
    "Sports": {
        "strong": (
            "sporting competition", "athletic competition", "sports team",
            "rugby union", "association football", "cricket match",
            "tennis tournament", "olympic games", "track and field",
            "playing field", "sports equipment",
        ),
        "support": (
            "sport", "athlete", "team", "match", "tournament", "player",
            "coach", "referee", "league", "football", "rugby", "cricket",
            "tennis", "swimming", "athletics", "competition",
        ),
    },
    "Technology": {
        "strong": (
            "computer software", "computer hardware", "computer network",
            "programming language", "artificial intelligence",
            "machine learning", "operating system", "database management",
            "web development", "cybersecurity", "robotics", "digital technology",
            "electronic device",
        ),
        "support": (
            "computer", "software", "hardware", "programming", "code",
            "digital", "internet", "network", "robot", "electronic",
            "database", "algorithm", "device", "technology", "data",
        ),
    },
    "Education": {
        "strong": (
            "teaching method", "learning process", "school curriculum",
            "educational institution", "classroom instruction",
            "student assessment", "academic qualification",
            "educational psychology", "lesson plan", "school examination",
        ),
        "support": (
            "education", "educational", "school", "teacher", "student",
            "learning", "teaching", "curriculum", "classroom", "lesson",
            "examination", "assessment", "academic", "university", "college",
        ),
    },
    "Finance": {
        "strong": (
            "financial institution", "financial statement", "foreign exchange",
            "exchange rate", "bank account", "banking system", "currency",
            "legal tender", "interest rate", "credit score", "income tax",
            "value added tax", "monetary policy", "balance of payments",
            "personal finance", "financial transaction", "accounting",
            "banknote", "debit card", "credit card", "currency", "dollar",
            "euro", "ruble", "pound sterling", "legal tender",
        ),
        "support": (
            "money", "cash", "dollar", "currency", "bank", "loan", "credit",
            "debt", "tax", "payment", "budget", "account", "financial",
            "interest", "income", "expense", "payroll", "insurance", "bill",
        ),
    },
    "Investments": {
        "strong": (
            "stock market", "share market", "equity investment",
            "investment portfolio", "mutual fund", "exchange traded fund",
            "government bond", "corporate bond", "bond market",
            "capital gains", "dividend yield", "securities market",
            "investment fund", "investment strategy", "asset allocation",
            "forex market", "foreign exchange market", "stock exchange",
            "shareholder", "investment trust", "dividend", "stockbroker",
            "brokerage", "capital gain",
        ),
        "support": (
            "invest", "investor", "investment", "portfolio", "dividend",
            "securities", "equity", "shares", "stocks", "bond", "yield",
            "capital gains", "fund", "broker", "trading", "forex",
        ),
    },
    "Geography": {
        "strong": (
            "physical geography", "human geography", "geographical feature",
            "capital city", "landform", "body of water", "mountain range",
            "river system", "climate zone", "geographic coordinates",
            "political boundary", "continent", "geographic region",
        ),
        "support": (
            "geography", "geographic", "geographical", "country", "city",
            "capital", "river", "mountain", "continent", "island", "region",
            "desert", "lake", "volcano", "map", "coast", "border",
        ),
    },
    "History": {
        "strong": (
            "historical event", "ancient civilization", "historical period",
            "world war", "industrial revolution", "american revolution",
            "french revolution", "colonial history", "medieval period",
            "historical figure", "archaeological evidence", "ancient empire",
        ),
        "support": (
            "history", "historical", "ancient", "medieval", "century",
            "civilization", "empire", "revolution", "war", "warfare",
            "colonial", "dynasty", "archaeology", "kingdom", "monarch",
        ),
    },
    "Business": {
        "strong": (
            "business management", "business organization", "business owner",
            "business strategy", "marketing strategy", "market research",
            "supply chain", "customer service", "retail business",
            "entrepreneurship", "corporate management", "business enterprise",
            "profit margin", "business operations",
        ),
        "support": (
            "business", "company", "enterprise", "entrepreneur", "commerce",
            "commercial", "marketing", "retail", "management", "customer",
            "consumer", "sales", "profit", "industry", "corporate", "trade",
        ),
    },
    "Health & Medicine": {
        "strong": (
            "medical condition", "healthcare system", "human anatomy",
            "clinical diagnosis", "medical treatment", "infectious disease",
            "mental health", "public health", "medical procedure",
            "pharmaceutical drug", "health professional", "patient care",
            "human physiology", "medical science",
        ),
        "support": (
            "health", "medical", "medicine", "disease", "anatomy", "doctor",
            "patient", "hospital", "clinical", "diagnosis", "treatment",
            "therapy", "pharmaceutical", "nutrition", "symptom", "organ",
            "physiology", "infection",
        ),
    },
}

def _phrase_present(text: str, phrase: str) -> bool:
    """Match a phrase on token boundaries, allowing flexible whitespace."""
    escaped = r"\s+".join(re.escape(part) for part in phrase.casefold().split())
    return bool(re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", text))


def classify_word_category(
    category: str,
    definition: str | None,
    clue: str | None,
    topic_labels: list[str],
) -> tuple[str, str]:
    """Assess whether a word's meaning belongs to one proposed subject category.

    The source topic is treated as a discovery hint only. Automatic acceptance
    requires category-specific evidence in the definition or clue. Distinctive
    phrases can qualify directly; weaker vocabulary needs at least two
    independent supporting terms. A single weak hit is sent for human review.

    This is a deterministic screening heuristic, not a semantic understanding
    system. It deliberately prefers false negatives (review) over silently
    adding a questionable category association.

    Returns:
        A pair of decision and explanation: STRONG, REVIEW or REJECT.
    """
    if category not in CATEGORY_RELEVANCE_RULES:
        return "REVIEW", "No word-level rules are configured for this category."

    evidence_text = " ".join(part for part in (definition or "", clue or "") if part)
    evidence_text = re.sub(r"\s+", " ", evidence_text.casefold()).strip()
    topic_text = " | ".join(topic_labels).casefold()

    if not evidence_text:
        return "REVIEW", "No definition or clue is available; topic membership alone is insufficient."

    rules = CATEGORY_RELEVANCE_RULES[category]
    strong_hits = [
        phrase for phrase in rules["strong"]
        if _phrase_present(evidence_text, phrase)
    ]
    support_hits = [
        phrase for phrase in rules["support"]
        if _phrase_present(evidence_text, phrase)
    ]

    if strong_hits:
        return "STRONG", "Distinctive definition/clue evidence: " + "; ".join(strong_hits[:4])

    # Two different support terms provide a more reliable signal than one
    # broad word such as "bank", "stock", "trade", "capital" or "management".
    if len(support_hits) >= 2:
        return "STRONG", "Multiple definition/clue indicators: " + "; ".join(support_hits[:5])

    if support_hits:
        return "REVIEW", "Only one broad definition/clue indicator: " + support_hits[0]

    # A topic label is only the reason this category was proposed. When an
    # actual definition/clue exists but contains no category indicators, reject
    # the association instead of allowing the topic label to overrule meaning.
    if topic_text:
        return "REJECT", "Definition/clue contains no category-specific evidence; topic membership alone is insufficient."

    return "REJECT", "No category-specific evidence found in the word meaning."


def write_classification_audit(
    candidates: list[dict[str, Any]],
    audit_path: Path,
) -> int:
    """Write every proposed word/category decision to a reviewable CSV file.

    One row is written for each candidate/category pair. The report preserves
    the source topic labels, definition, clue, decision and reason so reviewers
    can filter the results in a spreadsheet before approving an import.

    Returns:
        Number of decision rows written.
    """
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = (
        "word", "normalised_word", "category", "decision", "reason",
        "definition", "clue", "topic_labels", "difficulty",
        "game_suitability", "kid_appropriate", "content_rating",
    )
    count = 0
    with audit_path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        for item in candidates:
            for decision in item.get("classification_decisions", []):
                writer.writerow({
                    "word": item["word"],
                    "normalised_word": item["normalised_word"],
                    "category": decision["category"],
                    "decision": decision["decision"],
                    "reason": decision["reason"],
                    "definition": item.get("definition") or "",
                    "clue": item.get("clue") or "",
                    "topic_labels": " | ".join(decision["topic_labels"]),
                    "difficulty": item.get("difficulty") or "",
                    "game_suitability": item.get("game_suitability"),
                    "kid_appropriate": item.get("kid_appropriate"),
                    "content_rating": item.get("content_rating") or "",
                })
                count += 1
    return count


def build_candidates(
    vocabulary: list[dict[str, str]],
    scores: dict[str, dict[str, str]],
    definitions: dict[str, str],
    clues: dict[str, dict[str, str]],
    topic_membership: dict[str, dict[str, set[str]]],
    limit: int,
) -> list[dict[str, Any]]:
    """Build quality-filtered candidates and classify each category separately.

    Basic word, age-suitability and game-suitability filters remain unchanged.
    For every category proposed by Linguabase topic membership, the word's
    definition and clue are assessed independently. Only STRONG assignments
    are returned in ``categories`` and can reach the database importer.
    REVIEW and REJECT decisions are retained for the CSV audit.

    Args:
        vocabulary: Primary core vocabulary rows.
        scores: Quality labels indexed by lower-case headword.
        definitions: Definitions indexed by lower-case headword.
        clues: Clue records indexed by lower-case headword.
        topic_membership: Word-to-category-to-topic discovery mapping.
        limit: Maximum number of quality-filtered candidates; zero is unlimited.

    Returns:
        Candidate dictionaries, including all per-category decisions.
    """
    candidates: list[dict[str, Any]] = []

    for source in vocabulary:
        raw_word = source.get("word", "").strip()
        if not raw_word or not WORD_PATTERN.fullmatch(raw_word):
            continue
        if as_bool(source.get("is_mwe", "false")):
            continue
        if as_int(source.get("n_words", "1")) != 1:
            continue

        try:
            normalised = normalise_word(raw_word)
        except ValueError:
            continue

        if not 3 <= len(normalised) <= 16:
            continue

        per_category = topic_membership.get(normalised)
        if not per_category:
            continue

        score_row = scores.get(raw_word.casefold())
        if not score_row:
            continue

        rating = score_row.get("content_rating", "").strip().upper()
        kid_score = as_int(score_row.get("kid_appropriate", ""))
        game_score = as_int(score_row.get("game_suitability", ""))

        if rating != "G" or kid_score is None or kid_score < 4:
            continue
        if game_score is None or game_score < 4:
            continue

        definition = definitions.get(raw_word.casefold()) or None
        clue = choose_clue(clues.get(raw_word.casefold()))
        familiarity = as_float(source.get("familiarity_score", ""))

        if familiarity is not None and familiarity >= 0.72 and len(normalised) <= 8:
            difficulty = "easy"
        elif familiarity is not None and familiarity >= 0.35 and len(normalised) <= 12:
            difficulty = "medium"
        else:
            difficulty = "hard"

        topic_labels = {
            category: sorted(labels)
            for category, labels in per_category.items()
        }

        decisions: list[dict[str, Any]] = []
        strong_categories: list[str] = []

        for category, labels in topic_labels.items():
            decision, reason = classify_word_category(
                category=category,
                definition=definition,
                clue=clue,
                topic_labels=labels,
            )
            decisions.append({
                "category": category,
                "decision": decision,
                "reason": reason,
                "topic_labels": labels,
            })
            if decision == "STRONG":
                strong_categories.append(category)

        candidates.append({
            "word": raw_word,
            "normalised_word": normalised,
            "definition": definition,
            "clue": clue,
            "categories": sorted(strong_categories),
            "topic_labels": topic_labels,
            "classification_decisions": decisions,
            "difficulty": difficulty,
            "familiarity_score": familiarity,
            "game_suitability": game_score,
            "content_rating": rating,
            "kid_appropriate": kid_score,
            "sensitivity": as_int(score_row.get("sensitivity", "")),
        })

        if limit and len(candidates) >= limit:
            break

    return candidates


# ---------------------------------------------------------------------------
# Dynamic matching against the existing WordQuest subcategory catalogue
# ---------------------------------------------------------------------------

def _meaningful_tokens(value: str) -> set[str]:
    """Return meaningful lowercase tokens from a category or subcategory label."""
    tokens = set(TOKEN_PATTERN.findall(value.casefold().replace("&", " ")))
    return {
        token for token in tokens
        if token not in SUBCATEGORY_STOP_WORDS
        and token not in SUBCATEGORY_GENERIC_TOKENS
        and len(token) >= 4
    }


def match_subcategory(
    topic_labels: list[str],
    subcategories: list[Subcategory],
) -> Subcategory | None:
    """Find the strongest existing subcategory match for topic labels.

    Matching is intentionally conservative:
    1. A complete normalised subcategory name/slug phrase inside a topic label
       is a strong match.
    2. Otherwise, at least two meaningful tokens must overlap.
    3. A single shared token is accepted only when it is a relatively specific
       token of at least eight characters.

    This avoids assigning a word to a vaguely related subcategory merely
    because both labels contain generic terms such as "words", "types" or
    "science". If no sufficiently strong match exists, None is returned.

    Args:
        topic_labels: Linguabase topic labels associated with one WordQuest
            category for this word.
        subcategories: Existing active subcategories belonging to that
            WordQuest category.

    Returns:
        Best matching existing Subcategory, or None if there is no strong match.
    """
    best: tuple[int, str, Subcategory] | None = None

    for subcategory in subcategories:
        name = (subcategory.name or "").casefold().strip()
        slug = (subcategory.slug or "").casefold().replace("-", " ").replace("_", " ").strip()
        phrases = [phrase for phrase in (name, slug) if phrase]
        sub_tokens = _meaningful_tokens(" ".join(phrases))

        for topic in topic_labels:
            topic_normalised = re.sub(r"[^a-z0-9]+", " ", topic.casefold()).strip()
            topic_tokens = _meaningful_tokens(topic)

            exact_phrase = any(
                re.search(
                    rf"(?<![a-z0-9]){re.escape(re.sub(r'[^a-z0-9]+', ' ', phrase).strip())}(?![a-z0-9])",
                    topic_normalised,
                )
                for phrase in phrases
            )

            overlap = sub_tokens & topic_tokens
            if exact_phrase:
                score = 100 + len(sub_tokens)
            elif len(overlap) >= 2:
                score = 10 + len(overlap)
            elif len(overlap) == 1 and len(next(iter(overlap))) >= 8:
                score = 1
            else:
                continue

            candidate = (score, subcategory.name.casefold(), subcategory)
            if best is None or candidate[:2] > best[:2]:
                best = candidate

    return best[2] if best else None


def choose_primary_category(
    category_names: list[str],
    topic_labels: dict[str, list[str]],
    subcategories_by_category: dict[str, list[Subcategory]],
) -> tuple[str, Subcategory | None]:
    """Choose one legacy primary category and its optional matching subcategory.

    Word currently has a non-null ``category_id`` and a single
    ``subcategory_id``. Additional category memberships are stored separately
    in WordCategory. This function chooses a stable primary category, preferring
    a category with a strong existing subcategory match. Ties are alphabetical.

    Args:
        category_names: All WordQuest categories matched for the word.
        topic_labels: Linguabase topic labels grouped by WordQuest category.
        subcategories_by_category: Active existing subcategories by category.

    Returns:
        Pair of primary category name and matching Subcategory (or None).
    """
    choices: list[tuple[int, str, Subcategory | None]] = []

    for category_name in category_names:
        match = match_subcategory(
            topic_labels.get(category_name, []),
            subcategories_by_category.get(category_name, []),
        )
        choices.append((1 if match else 0, category_name, match))

    # Prefer a category with a valid subcategory; alphabetical ordering makes
    # the choice deterministic when multiple categories have equal strength.
    choices.sort(key=lambda item: (-item[0], item[1]))
    _, selected_name, selected_subcategory = choices[0]
    return selected_name, selected_subcategory


# ---------------------------------------------------------------------------
# Database preview and transactional insertion
# ---------------------------------------------------------------------------

def preview_and_optionally_import(
    candidates: list[dict[str, Any]],
    write: bool,
    approve: bool,
    audit_file: Path,
) -> None:
    """Report assignments and optionally insert new words/category links.

    The function loads active categories and subcategories from the database.
    Existing words are not modified. For existing words, only missing
    WordCategory associations are inserted. New words receive a primary
    category, an optional existing primary subcategory, source provenance and
    quality metadata. All writes are committed in one transaction; errors
    trigger rollback.

    Args:
        candidates: Filtered candidate records from build_candidates.
        write: Whether inserts are permitted. False means report-only dry run.
        approve: Whether newly inserted words should be approved immediately.
        audit_file: CSV destination for every classification decision.
    """
    audit_rows = write_classification_audit(candidates, audit_file)
    print(f"Classification audit CSV:        {audit_file}")
    print(f"Classification decision rows:    {audit_rows:,}")

    with SessionLocal() as db:
        try:
            category_rows = list(
                db.scalars(select(Category).where(Category.active.is_(True)))
            )
            category_ids = {category.name: category.id for category in category_rows}

            required_categories = set(TOPIC_PATTERNS)
            missing_categories = required_categories - set(category_ids)
            if missing_categories:
                raise RuntimeError(
                    "Missing active WordQuest categories: "
                    + ", ".join(sorted(missing_categories))
                )

            subcategory_rows = list(
                db.scalars(select(Subcategory).where(Subcategory.active.is_(True)))
            )
            subcategories_by_category: dict[str, list[Subcategory]] = {
                name: [] for name in required_categories
            }
            category_name_by_id = {
                category.id: category.name for category in category_rows
            }
            for subcategory in subcategory_rows:
                category_name = category_name_by_id.get(subcategory.category_id)
                if category_name in subcategories_by_category:
                    subcategories_by_category[category_name].append(subcategory)

            existing_rows = db.execute(
                select(Word.id, Word.normalised_word).where(Word.language == "en")
            ).all()
            existing_ids = {
                normalised: word_id
                for word_id, normalised in existing_rows
            }
            existing_links = set(
                db.execute(
                    select(WordCategory.word_id, WordCategory.category_id)
                ).all()
            )

            new_words: list[Word] = []
            new_links: list[WordCategory] = []
            duplicate_count = 0
            new_association_count = 0
            subcategory_match_count = 0
            subcategory_unmatched_count = 0
            category_counts = {name: 0 for name in sorted(required_categories)}
            decision_counts = {"STRONG": 0, "REVIEW": 0, "REJECT": 0}
            review_assignment_count = 0
            rejected_assignment_count = 0
            subcategory_counts: dict[str, int] = {}

            for item in candidates:
                for decision in item.get("classification_decisions", []):
                    decision_name = decision.get("decision", "REVIEW")
                    if decision_name in decision_counts:
                        decision_counts[decision_name] += 1
                    if decision_name == "REVIEW":
                        review_assignment_count += 1
                    elif decision_name == "REJECT":
                        rejected_assignment_count += 1

                # ``categories`` contains STRONG assignments only. REVIEW and
                # REJECT decisions remain in the audit CSV and never become
                # database associations.
                target_names = [
                    name for name in item["categories"]
                    if name in category_ids
                ]
                if not target_names:
                    continue

                for name in target_names:
                    category_counts[name] += 1

                existing_id = existing_ids.get(item["normalised_word"])
                if existing_id:
                    duplicate_count += 1

                    # Do not modify an existing Word or its primary category.
                    # Only add category associations that are currently absent.
                    for name in target_names:
                        pair = (existing_id, category_ids[name])
                        if pair not in existing_links:
                            new_links.append(
                                WordCategory(
                                    category_id=category_ids[name],
                                    word_id=existing_id,
                                )
                            )
                            existing_links.add(pair)
                            new_association_count += 1
                    continue

                primary_name, primary_subcategory = choose_primary_category(
                    target_names,
                    item.get("topic_labels", {}),
                    subcategories_by_category,
                )
                if primary_subcategory:
                    subcategory_match_count += 1
                    subcategory_counts[primary_subcategory.name] = (
                        subcategory_counts.get(primary_subcategory.name, 0) + 1
                    )
                else:
                    subcategory_unmatched_count += 1

                word_id = new_id()
                new_words.append(
                    Word(
                        id=word_id,
                        category_id=category_ids[primary_name],
                        subcategory_id=(
                            primary_subcategory.id if primary_subcategory else None
                        ),
                        word=item["word"],
                        normalised_word=item["normalised_word"],
                        definition=item["definition"],
                        clue=item["clue"],
                        language="en",
                        difficulty=item["difficulty"],
                        approved=approve,
                        source_name=DATASET_SOURCE,
                        source_version=DATASET_VERSION,
                        source_license=DATASET_LICENSE,
                        source_url=DATASET_PAGE_URL,
                        familiarity_score=item["familiarity_score"],
                        game_suitability=item["game_suitability"],
                        content_rating=item["content_rating"],
                        kid_appropriate=item["kid_appropriate"],
                        sensitivity=item["sensitivity"],
                    )
                )
                existing_ids[item["normalised_word"]] = word_id

                # Every matched subject category is retained in the many-to-many
                # association table, including the selected primary category.
                for name in target_names:
                    pair = (word_id, category_ids[name])
                    if pair not in existing_links:
                        new_links.append(
                            WordCategory(
                                category_id=category_ids[name],
                                word_id=word_id,
                            )
                        )
                        existing_links.add(pair)

            print("\nWordQuest / Linguabase import report")
            print("-----------------------------------")
            print(f"Source version:                  {DATASET_VERSION}")
            print(f"Eligible candidates inspected:  {len(candidates):,}")
            print(f"Existing words skipped:          {duplicate_count:,}")
            print(f"New words ready:                 {len(new_words):,}")
            print(f"New category links ready:        {len(new_links):,}")
            print(f"New links for existing words:    {new_association_count:,}")
            print(
                "Approval status for new words: "
                f"{'approved' if approve else 'pending review'}"
            )

            print("\nWord/category classification decisions:")
            for decision_name in ("STRONG", "REVIEW", "REJECT"):
                print(f"  {decision_name:<10} {decision_counts[decision_name]:>9,}")
            print(f"  Review assignments:          {review_assignment_count:>9,}")
            print(f"  Rejected assignments:         {rejected_assignment_count:>9,}")

            print("\nStrong candidate assignments by category:")
            for name, count in category_counts.items():
                print(f"  {name:<18} {count:>9,}")

            print("\nPrimary subcategory assignments for new words:")
            if subcategory_counts:
                for name, count in sorted(subcategory_counts.items()):
                    print(f"  {name:<28} {count:>9,}")
            else:
                print("  No confident existing subcategory matches.")

            print(f"\nNew words with a subcategory:    {subcategory_match_count:,}")
            print(f"New words without a subcategory: {subcategory_unmatched_count:,}")

            if not write:
                print("\nDRY RUN: no database records were changed.")
                print("Only STRONG assignments are eligible for database insertion.")
                print("REVIEW assignments are recorded in the audit CSV.")
                print("Inspect the CSV before rerunning with --write.")
                return

            db.add_all(new_words)
            db.add_all(new_links)
            db.commit()

            print("\nImport committed successfully.")
            print(f"Inserted words:                  {len(new_words):,}")
            print(f"Inserted category links:         {len(new_links):,}")

        except Exception:
            db.rollback()
            raise


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main() -> int:
    """Execute the source loading, filtering, preview and optional import flow.

    Returns:
        Process exit code: 0 on success, 1 on failure, 130 on Ctrl+C.
    """
    args = parse_args()
    cache_dir = Path(args.cache_dir)

    try:
        vocabulary, scores, definitions, clues, topic_membership = (
            load_source_tables(cache_dir)
        )
        candidates = build_candidates(
            vocabulary=vocabulary,
            scores=scores,
            definitions=definitions,
            clues=clues,
            topic_membership=topic_membership,
            limit=args.limit,
        )
        preview_and_optionally_import(
            candidates=candidates,
            write=args.write,
            approve=args.approve,
            audit_file=Path(args.audit_file),
        )
        return 0

    except KeyboardInterrupt:
        print(
            "\nImport cancelled. Any uncommitted database changes were rolled back.",
            file=sys.stderr,
        )
        return 130
    except Exception as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())