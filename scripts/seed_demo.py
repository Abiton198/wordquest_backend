
"""Insert starter content into the configured WordQuest database."""

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.content import Category, Word
from app.services.puzzle_generator import normalise_word


DEMO_CONTENT = {
    "Science": [
        "ROBOTICS", "SCIENCE", "PLANET", "PYTHON",
        "MATHEMATICS", "BIOLOGY", "CHEMISTRY", "PHYSICS",
    ],
    "Technology": [
        "COMPUTER", "SOFTWARE", "HARDWARE", "INTERNET",
        "NETWORK", "DATABASE", "CODING", "DIGITAL",
    ],
    "Agriculture": [
        "FARMING", "HARVEST", "TRACTOR", "LIVESTOCK",
        "SOIL", "CROPS", "IRRIGATION", "SEEDS",
    ],
    "Sports": [
        "RUGBY", "FOOTBALL", "CRICKET", "TENNIS",
        "ATHLETICS", "HOCKEY", "SWIMMING", "CYCLING",
    ],
    "Nature": [
        "WILDLIFE", "FOREST", "OCEAN", "ELEPHANT",
        "GIRAFFE", "DOLPHIN", "FLOWER", "MOUNTAIN",
    ],
}


def main():
    with SessionLocal() as db:
        try:
            for name, words in DEMO_CONTENT.items():
                slug = name.lower().replace(" ", "-")

                category = db.scalar(
                    select(Category).where(Category.slug == slug)
                )

                if category is None:
                    category = Category(
                        name=name,
                        slug=slug,
                        description=f"Starter {name.lower()} word collection",
                    )
                    db.add(category)
                    db.flush()

                for value in words:
                    normalised = normalise_word(value)

                    exists = db.scalar(
                        select(Word).where(
                            Word.normalised_word == normalised,
                            Word.language == "en",
                        )
                    )

                    if exists is None:
                        db.add(
                            Word(
                                category_id=category.id,
                                word=value,
                                normalised_word=normalised,
                                language="en",
                                difficulty="easy",
                                approved=True,
                            )
                        )

            db.commit()
            print("WordQuest demo categories and words are ready.")

        except Exception:
            db.rollback()
            raise


if __name__ == "__main__":
    main()
