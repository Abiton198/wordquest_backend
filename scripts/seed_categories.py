
"""
Seed WordQuest's initial category and subcategory catalogue.

Purpose:
    Create the initial 12 WordQuest categories and their suggested
    subcategories in the configured database.

Important design decisions:
    1. Existing categories are preserved.
    2. Existing vocabulary records are never modified or deleted.
    3. Existing subcategories are preserved.
    4. Re-running this script does not create duplicates.
    5. New categories can be added later by extending CATEGORY_DATA.
    6. The script uses the same database configuration and SQLAlchemy
       session factory as the main WordQuest application.

Usage:
    Preview changes without saving:
        python -m scripts.seed_categories --dry-run

    Apply changes:
        python -m scripts.seed_categories

Database:
    Uses app.db.session.SessionLocal, which reads DATABASE_URL from
    the application's environment configuration.
"""

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.content import Category, Subcategory


# ---------------------------------------------------------------------
# INITIAL CATEGORY CATALOGUE
# ---------------------------------------------------------------------
# Each category contains:
#   name:          User-facing category name.
#   slug:          Stable URL/API identifier.
#   description:   Short explanation of the category.
#   icon:           Emoji used by the frontend, where supported.
#   subcategories: Initial topics belonging to this category.
#
# To add another category in the future, add another dictionary here.
# No database migration is required for ordinary category additions.
# ---------------------------------------------------------------------

CATEGORY_DATA = [
    {
        "name": "Agriculture",
        "slug": "agriculture",
        "description": "Farming, crops, livestock and agricultural practices.",
        "icon": "🌾",
        "subcategories": [
            ("Crops", "crops"),
            ("Livestock", "livestock"),
            ("Soil and Irrigation", "soil-irrigation"),
            ("Farming Equipment", "farming-equipment"),
        ],
    },
    {
        "name": "Nature",
        "slug": "nature",
        "description": "Animals, plants, ecosystems and the natural world.",
        "icon": "🌿",
        "subcategories": [
            ("Animals", "animals"),
            ("Plants and Trees", "plants-trees"),
            ("Birds", "birds"),
            ("Ecosystems", "ecosystems"),
        ],
    },
    {
        "name": "Science",
        "slug": "science",
        "description": "Scientific concepts, discoveries and disciplines.",
        "icon": "🔬",
        "subcategories": [
            ("Physics", "physics"),
            ("Chemistry", "chemistry"),
            ("Biology", "biology"),
            ("Astronomy", "astronomy"),
        ],
    },
    {
        "name": "Sports",
        "slug": "sports",
        "description": "Sports, games, competitions and athletic activities.",
        "icon": "🏆",
        "subcategories": [
            ("Rugby", "rugby"),
            ("Football", "football"),
            ("Cricket", "cricket"),
            ("Athletics", "athletics"),
        ],
    },
    {
        "name": "Technology",
        "slug": "technology",
        "description": "Computing, digital technology and modern inventions.",
        "icon": "💻",
        "subcategories": [
            ("Computing", "computing"),
            ("Artificial Intelligence", "artificial-intelligence"),
            ("Robotics", "robotics"),
            ("Electronics", "electronics"),
        ],
    },
    {
        "name": "Education",
        "slug": "education",
        "description": "Learning, teaching, academic subjects and education systems.",
        "icon": "📚",
        "subcategories": [
            ("Mathematics", "mathematics"),
            ("Languages", "languages"),
            ("School Subjects", "school-subjects"),
            ("Learning and Teaching", "learning-teaching"),
        ],
    },
    {
        "name": "Finance",
        "slug": "finance",
        "description": "Money management, banking, accounting and financial systems.",
        "icon": "💳",
        "subcategories": [
            ("Banking", "banking"),
            ("Accounting", "accounting"),
            ("Budgeting", "budgeting"),
            ("Economics", "economics"),
            ("Personal Finance", "personal-finance"),
        ],
    },
    {
        "name": "Investments",
        "slug": "investments",
        "description": "Investment markets, assets, strategies and risk management.",
        "icon": "📈",
        "subcategories": [
            ("Stocks and Shares", "stocks-shares"),
            ("Bonds", "bonds"),
            ("Investment Funds", "investment-funds"),
            ("Investment Principles", "investment-principles"),
            ("Risk Management", "risk-management"),
        ],
    },
    {
        "name": "Geography",
        "slug": "geography",
        "description": "Countries, continents, landscapes, climate and physical geography.",
        "icon": "🌍",
        "subcategories": [
            ("Countries and Capitals", "countries-capitals"),
            ("Landforms", "landforms"),
            ("Oceans and Seas", "oceans-seas"),
            ("Climate", "climate"),
        ],
    },
    {
        "name": "History",
        "slug": "history",
        "description": "Historical periods, events, people and civilisations.",
        "icon": "🏛️",
        "subcategories": [
            ("Ancient History", "ancient-history"),
            ("World History", "world-history"),
            ("Civilisations", "civilisations"),
            ("Historical Figures", "historical-figures"),
        ],
    },
    {
        "name": "Business",
        "slug": "business",
        "description": "Entrepreneurship, organisations, management and commerce.",
        "icon": "🏢",
        "subcategories": [
            ("Entrepreneurship", "entrepreneurship"),
            ("Marketing", "marketing"),
            ("Management", "management"),
            ("Business Operations", "business-operations"),
        ],
    },
    {
        "name": "Health & Medicine",
        "slug": "health-medicine",
        "description": "Human biology, anatomy, nutrition and medical science.",
        "icon": "🩺",
        "subcategories": [
            ("Anatomy", "anatomy"),
            ("Nutrition", "nutrition"),
            ("Medical Science", "medical-science"),
            ("Human Biology", "human-biology"),
        ],
    },
]


def get_or_create_category(
    db: Session,
    category_data: dict,
) -> tuple[Category, bool]:
    """
    Find an existing category or create it when it does not exist.

    The category slug is the preferred stable identifier. The name is
    checked as a secondary safeguard because the database also enforces
    unique category names.

    Existing category records are deliberately not overwritten. This
    prevents a future seed run from undoing an administrator's changes
    to descriptions, icons or active status.

    Args:
        db: Active SQLAlchemy database session.
        category_data: Category definition from CATEGORY_DATA.

    Returns:
        A tuple containing:
            - The matching or newly created Category object.
            - True if a new record was created, otherwise False.

    Raises:
        ValueError: If an existing name and slug identify conflicting
            category records.
    """
    slug = category_data["slug"]
    name = category_data["name"]

    category = db.scalar(
        select(Category).where(Category.slug == slug)
    )

    if category:
        if category.name != name:
            raise ValueError(
                f"Category slug '{slug}' already belongs to "
                f"'{category.name}', not '{name}'."
            )

        return category, False

    # A category may already exist under its name but have a different slug.
    # Do not silently create a second record or change an existing identifier.
    category_by_name = db.scalar(
        select(Category).where(Category.name == name)
    )

    if category_by_name:
        raise ValueError(
            f"Category '{name}' already exists with slug "
            f"'{category_by_name.slug}'. Review the catalogue before continuing."
        )

    category = Category(
        name=name,
        slug=slug,
        description=category_data["description"],
        icon=category_data["icon"],
        language="en",
        active=True,
    )

    db.add(category)

    # Flush sends the INSERT to the database and populates the generated ID.
    # It does not commit the transaction.
    db.flush()

    return category, True


def get_or_create_subcategory(
    db: Session,
    category: Category,
    name: str,
    slug: str,
) -> bool:
    """
    Find or create a subcategory under its parent category.

    Subcategory slugs are unique within a category, rather than globally.
    This allows different categories to use the same slug where appropriate.

    Existing records are left untouched.

    Args:
        db: Active SQLAlchemy database session.
        category: Parent Category object.
        name: Human-readable subcategory name.
        slug: Stable identifier within the parent category.

    Returns:
        True if a new subcategory was created, otherwise False.

    Raises:
        ValueError: If the supplied name or slug conflicts with an
            existing subcategory under this category.
    """
    existing = db.scalar(
        select(Subcategory).where(
            Subcategory.category_id == category.id,
            Subcategory.slug == slug,
        )
    )

    if existing:
        if existing.name != name:
            raise ValueError(
                f"Subcategory slug '{slug}' under '{category.name}' "
                f"already belongs to '{existing.name}', not '{name}'."
            )

        return False

    existing_by_name = db.scalar(
        select(Subcategory).where(
            Subcategory.category_id == category.id,
            Subcategory.name == name,
        )
    )

    if existing_by_name:
        raise ValueError(
            f"Subcategory '{name}' under '{category.name}' already "
            f"exists with slug '{existing_by_name.slug}'."
        )

    db.add(
        Subcategory(
            category_id=category.id,
            name=name,
            slug=slug,
            active=True,
        )
    )

    return True


def seed_catalogue(db: Session) -> dict[str, int]:
    """
    Seed all configured categories and their subcategories.

    The function is idempotent: it only inserts missing records. It does
    not remove, rename, deactivate or otherwise overwrite existing records.

    Args:
        db: Active SQLAlchemy database session.

    Returns:
        Counts of categories and subcategories created and already present.

    Raises:
        ValueError: If the configured catalogue conflicts with existing
            category or subcategory identifiers.
    """
    results = {
        "categories_created": 0,
        "categories_existing": 0,
        "subcategories_created": 0,
        "subcategories_existing": 0,
    }

    for category_data in CATEGORY_DATA:
        category, created = get_or_create_category(db, category_data)

        if created:
            results["categories_created"] += 1
            print(f"[NEW CATEGORY] {category.name}")
        else:
            results["categories_existing"] += 1
            print(f"[EXISTING CATEGORY] {category.name}")

        # The category must be flushed before its ID can be used as a
        # foreign key in the subcategory table.
        db.flush()

        for name, slug in category_data["subcategories"]:
            created_subcategory = get_or_create_subcategory(
                db=db,
                category=category,
                name=name,
                slug=slug,
            )

            if created_subcategory:
                results["subcategories_created"] += 1
                print(f"    [NEW SUBCATEGORY] {name}")
            else:
                results["subcategories_existing"] += 1
                print(f"    [EXISTING SUBCATEGORY] {name}")

    return results


def main() -> int:
    """
    Run the category seeding operation from the command line.

    The optional --dry-run argument performs all inserts inside a database
    transaction and then rolls them back. This allows the operator to inspect
    the proposed changes before permanently saving them.

    Returns:
        Process exit code: 0 for success, 1 for failure.
    """
    parser = argparse.ArgumentParser(
        description="Seed the initial WordQuest category catalogue."
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the changes and roll back instead of saving them.",
    )

    args = parser.parse_args()
    db = SessionLocal()

    try:
        print("\nWordQuest category catalogue seeding")
        print("------------------------------------")

        results = seed_catalogue(db)

        if args.dry_run:
            db.rollback()
            print("\nDRY RUN: Changes were rolled back. Nothing was saved.")
        else:
            db.commit()
            print("\nSUCCESS: Category catalogue saved to the database.")

        print("\nSummary")
        print("-------")

        for key, value in results.items():
            print(f"{key.replace('_', ' ').title()}: {value}")

        return 0

    except Exception as exc:
        # Roll back the complete operation so that a conflict cannot leave
        # a partially seeded catalogue in the database.
        db.rollback()

        print("\nERROR: Category seeding failed.")
        print(f"Reason: {exc}")

        return 1

    finally:
        # Always release the database connection back to the connection pool.
        db.close()


if __name__ == "__main__":
    sys.exit(main())
