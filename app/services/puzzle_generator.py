"""Deterministic-testable word-search generator supporting all eight directions."""
from dataclasses import dataclass
import random
import string
from typing import Iterable

DIRECTIONS: dict[str, tuple[int, int]] = {
    "east": (0, 1),
    "west": (0, -1),
    "south": (1, 0),
    "north": (-1, 0),
    "south_east": (1, 1),
    "north_west": (-1, -1),
    "south_west": (1, -1),
    "north_east": (-1, 1),
}

DIFFICULTY_CONFIG = {
    "easy": {"size": 8, "min_words": 5, "max_words": 8},
    "medium": {"size": 12, "min_words": 10, "max_words": 15},
    "hard": {"size": 16, "min_words": 15, "max_words": 25},
}


@dataclass(frozen=True)
class PlacedWord:
    word: str
    start_row: int
    start_col: int
    end_row: int
    end_col: int
    direction: str


@dataclass
class GeneratedPuzzle:
    grid: list[list[str]]
    words: list[PlacedWord]
    size: int


class PuzzleGenerationError(ValueError):
    pass


def normalise_word(value: str) -> str:
    """Convert a phrase into A-Z grid characters for the initial English release."""
    cleaned = "".join(ch for ch in value.upper() if ch in string.ascii_uppercase)
    if not cleaned:
        raise ValueError(f"Word {value!r} contains no A-Z letters")
    return cleaned


def _fits(grid: list[list[str]], word: str, row: int, col: int, dr: int, dc: int) -> bool:
    size = len(grid)
    for offset, char in enumerate(word):
        r, c = row + offset * dr, col + offset * dc
        if not (0 <= r < size and 0 <= c < size):
            return False
        existing = grid[r][c]
        if existing not in ("", char):
            return False
    return True


def generate_puzzle(
    words: Iterable[str],
    size: int,
    *,
    seed: int | None = None,
    max_restarts: int = 80,
    max_placement_attempts: int = 500,
) -> GeneratedPuzzle:
    """Place all supplied words or fail; never return a partially populated puzzle."""
    rng = random.Random(seed)
    cleaned = list(dict.fromkeys(normalise_word(word) for word in words))
    if not cleaned:
        raise PuzzleGenerationError("At least one word is required")
    if any(len(word) > size for word in cleaned):
        too_long = [word for word in cleaned if len(word) > size]
        raise PuzzleGenerationError(f"Words exceed the {size}x{size} grid: {too_long}")

    for _ in range(max_restarts):
        grid = [["" for _ in range(size)] for _ in range(size)]
        placed: list[PlacedWord] = []
        # Longest-first improves packing; random tie-breaking keeps puzzles varied.
        ordered = sorted(cleaned, key=lambda word: (-len(word), rng.random()))
        failed = False
        for word in ordered:
            candidates = list(DIRECTIONS.items())
            rng.shuffle(candidates)
            success = False
            for _attempt in range(max_placement_attempts):
                direction, (dr, dc) = rng.choice(candidates)
                row, col = rng.randrange(size), rng.randrange(size)
                if not _fits(grid, word, row, col, dr, dc):
                    continue
                for offset, char in enumerate(word):
                    grid[row + offset * dr][col + offset * dc] = char
                placed.append(PlacedWord(word, row, col, row + (len(word)-1)*dr, col + (len(word)-1)*dc, direction))
                success = True
                break
            if not success:
                failed = True
                break
        if not failed:
            for r in range(size):
                for c in range(size):
                    if not grid[r][c]:
                        grid[r][c] = rng.choice(string.ascii_uppercase)
            result = GeneratedPuzzle(grid=grid, words=placed, size=size)
            validate_generated_puzzle(result)
            return result
    raise PuzzleGenerationError("Could not fit all words. Try fewer words or a larger grid.")


def validate_generated_puzzle(puzzle: GeneratedPuzzle) -> bool:
    """Verify every saved answer coordinate reconstructs its intended word."""
    for item in puzzle.words:
        dr = (item.end_row > item.start_row) - (item.end_row < item.start_row)
        dc = (item.end_col > item.start_col) - (item.end_col < item.start_col)
        if item.direction not in DIRECTIONS or DIRECTIONS[item.direction] != (dr, dc):
            raise PuzzleGenerationError(f"Invalid direction metadata for {item.word}")
        chars = []
        row, col = item.start_row, item.start_col
        while True:
            chars.append(puzzle.grid[row][col])
            if (row, col) == (item.end_row, item.end_col):
                break
            row += dr
            col += dc
        if "".join(chars) != item.word:
            raise PuzzleGenerationError(f"Word reconstruction failed for {item.word}")
    return True


def difficulty_settings(difficulty: str) -> dict[str, int]:
    try:
        return DIFFICULTY_CONFIG[difficulty.lower()]
    except KeyError as exc:
        raise ValueError("Difficulty must be easy, medium or hard") from exc
