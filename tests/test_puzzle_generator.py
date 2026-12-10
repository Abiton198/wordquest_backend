import pytest
from app.services.puzzle_generator import (
    DIRECTIONS, PuzzleGenerationError, generate_puzzle, normalise_word,
    validate_generated_puzzle,
)
from app.services.puzzle_validator import validate_selection


def test_all_eight_direction_vectors_are_defined():
    assert len(DIRECTIONS) == 8
    assert set(DIRECTIONS) == {
        "east", "west", "south", "north",
        "south_east", "north_west", "south_west", "north_east",
    }


@pytest.mark.parametrize("seed", range(25))
def test_generated_grid_contains_every_word(seed):
    words = ["ROBOTICS", "SCIENCE", "PLANET", "PYTHON", "MATH"]
    puzzle = generate_puzzle(words, 12, seed=seed)
    assert validate_generated_puzzle(puzzle)
    assert {item.word for item in puzzle.words} == set(words)
    assert len(puzzle.grid) == 12
    assert all(len(row) == 12 for row in puzzle.grid)
    assert all(cell and len(cell) == 1 for row in puzzle.grid for cell in row)


def test_matching_letters_can_overlap():
    puzzle = generate_puzzle(["CAT", "CAR"], 8, seed=7)
    assert validate_generated_puzzle(puzzle)


def test_rejects_word_longer_than_grid():
    with pytest.raises(PuzzleGenerationError):
        generate_puzzle(["TECHNOLOGY"], 5, seed=1)


def test_rejects_empty_word_content():
    with pytest.raises(ValueError):
        normalise_word("123 !!!")


def test_selection_is_correct_in_both_drag_directions():
    puzzle = generate_puzzle(["ROBOT"], 8, seed=12)
    answer = puzzle.words[0]
    forward = validate_selection(
        (answer.start_row, answer.start_col),
        (answer.end_row, answer.end_col), puzzle.words,
    )
    reverse = validate_selection(
        (answer.end_row, answer.end_col),
        (answer.start_row, answer.start_col), puzzle.words,
    )
    assert forward.correct and reverse.correct
    assert forward.word == reverse.word == "ROBOT"


def test_incorrect_selection_is_rejected():
    puzzle = generate_puzzle(["ROBOT"], 8, seed=12)
    answer = puzzle.words[0]
    result = validate_selection((0, 0), (0, 1), puzzle.words)
    if (0, 0) == (answer.start_row, answer.start_col) and (0, 1) == (answer.end_row, answer.end_col):
        pytest.skip("Randomly generated answer happened to occupy test coordinates")
    assert not result.correct
    assert result.status == "incorrect"
