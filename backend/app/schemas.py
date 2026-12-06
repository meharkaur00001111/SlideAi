from __future__ import annotations
from typing import Any
from pydantic import BaseModel, Field, EmailStr, model_validator

class Register(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=72)
    name: str = Field(min_length=1, max_length=100)

class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=72)

class GeminiKeyInput(BaseModel):
    api_key: str = Field(min_length=20, max_length=512)

class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=8, max_length=5000)
    slide_count: int = Field(default=8, ge=3, le=20)
    audience: str = "General audience"
    tone: str = "Professional"
    presentation_type: str = "Business presentation"
    theme: str = "midnight"
    language: str = "English"
    visual_style: str = "Editorial"
    document_ids: list[str] = Field(default_factory=list, max_length=20)
    web_research: bool = False
    allow_scaffold: bool = False
    image_search: bool = True

class TableData(BaseModel):
    rows: list[list[str]] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_dimensions(self):
        column_count=len(self.rows[0])
        if not 1<=column_count<=6 or any(len(row)!=column_count for row in self.rows):
            raise ValueError("Tables must have one to six consistent columns")
        if any(len(cell)>200 for row in self.rows for cell in row):
            raise ValueError("Table cells must be 200 characters or fewer")
        return self

class Slide(BaseModel):
    id: str
    title: str
    subtitle: str = ""
    slide_type: str = "content"
    body: str = ""
    bullets: list[str] = Field(default_factory=list)
    speaker_notes: str = ""
    image_description: str = ""
    source_references: list[str] = Field(default_factory=list)
    layout_type: str = "content"
    chart_data: ChartData | None = None
    table_data: TableData | None = None
    image_asset_id: str | None = None
    image_source: dict[str, str] | None = None
    design: dict[str, Any] = Field(default_factory=dict)
    elements: list[dict[str, Any]] = Field(default_factory=list)

class PresentationUpdate(BaseModel):
    title: str | None = None
    slides: list[Slide] | None = None
    theme: str | None = None

class SlideEditInstruction(BaseModel):
    instruction: str = Field(min_length=4, max_length=1000)

class ReorderSlides(BaseModel):
    slide_ids: list[str] = Field(min_length=1, max_length=30)

class ChartSeries(BaseModel):
    name: str = "Series"
    values: list[float] = Field(min_length=1, max_length=12)

class ChartData(BaseModel):
    chart_type: str = "bar"
    title: str = Field(max_length=120)
    labels: list[str] = Field(min_length=1, max_length=12)
    series: list[ChartSeries] = Field(min_length=1, max_length=4)
    source_reference: str | None = None
    illustrative: bool = False

    @model_validator(mode="after")
    def validate_series(self):
        if self.chart_type not in {"bar", "line", "pie"}:
            raise ValueError("Unsupported chart type")
        if any(len(s.values) != len(self.labels) for s in self.series):
            raise ValueError("Every series must match the chart labels")
        if self.chart_type == "pie" and len(self.series) != 1:
            raise ValueError("Pie charts accept one series")
        return self
