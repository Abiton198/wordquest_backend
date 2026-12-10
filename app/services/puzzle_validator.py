from dataclasses import dataclass
from app.services.puzzle_generator import PlacedWord


@dataclass(frozen=True)
class SelectionResult:
    correct: bool
    word: str | None
    status: str
    message: str


def validate_selection(
    start: tuple[int, int],
    end: tuple[int, int],
    answer_words: list[PlacedWord],
    already_found: set[str] | None = None,
) -> SelectionResult:
    """Match a straight-line selection to saved answer endpoints in either drag direction."""
    already_found = already_found or set()
    for answer in answer_words:
        endpoints = {(answer.start_row, answer.start_col), (answer.end_row, answer.end_col)}
        if {start, end} == endpoints:
            if answer.word in already_found:
                return SelectionResult(False, answer.word, "already_found", "This word has already been found.")
            return SelectionResult(True, answer.word, "found", "Correct word!")
    return SelectionResult(False, None, "incorrect", "That selection is not a hidden word.")
