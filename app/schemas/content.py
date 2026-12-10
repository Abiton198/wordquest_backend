from pydantic import BaseModel, ConfigDict, Field


class CategoryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    slug: str = Field(min_length=2, max_length=120)
    description: str | None = None
    icon: str | None = None
    language: str = "en"


class CategoryRead(CategoryCreate):
    id: str
    active: bool
    model_config = ConfigDict(from_attributes=True)


class WordCreate(BaseModel):
    category_id: str
    subcategory_id: str | None = None
    word: str = Field(min_length=1, max_length=60)
    definition: str | None = None
    language: str = "en"
    difficulty: str = "medium"


class WordRead(BaseModel):
    id: str
    category_id: str
    word: str
    definition: str | None
    language: str
    difficulty: str
    model_config = ConfigDict(from_attributes=True)
