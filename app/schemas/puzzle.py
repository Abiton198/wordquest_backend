from pydantic import BaseModel, Field


class GeneratePuzzleRequest(BaseModel):
    words: list[str] | None = Field(default=None, min_length=1, max_length=25)
    category_id: str | None = None
    subcategory_id: str | None = None
    difficulty: str = "easy"
    title: str | None = None
    language: str = "en"
    seed: int | None = None


class PuzzleRead(BaseModel):
    id: str
    title: str
    difficulty: str
    grid_size: int
    grid: list[list[str]]
    word_list: list[str]
    generation_type: str


class SelectionRequest(BaseModel):
    start_row: int = Field(ge=0)
    start_col: int = Field(ge=0)
    end_row: int = Field(ge=0)
    end_col: int = Field(ge=0)


class SelectionResponse(BaseModel):
    correct: bool
    word: str | None
    status: str
    message: str
    words_found: int
    total_words: int
