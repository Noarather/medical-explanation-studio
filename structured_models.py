"""Strict Pydantic v2 response contracts for DeepSeek JSON tasks."""

from __future__ import annotations

from typing import Literal
from functools import lru_cache
import json
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExplanationBlock(StrictModel):
    section: Literal["analysis", "answerBasis", "pitfalls", "clinicalNotes"]
    type: Literal["paragraph", "list", "table", "callout"]
    title: str = Field(default="", max_length=80)
    text: str | None = None
    items: list[str] | None = None
    columns: list[str] | None = None
    rows: list[list[str]] | None = None
    tone: Literal["info", "important", "warning"] | None = None


class EvidenceContext(StrictModel):
    evidenceId: str
    contextSummary: str = Field(default="", max_length=500)
    excerpt: str | None = None
    highlights: list[str] | None = None
    supportsOptions: list[str] = Field(default_factory=list)
    supportPoint: str = Field(default="", max_length=80)


class MnemonicSelection(StrictModel):
    entryId: str = Field(default="", max_length=100)
    reason: str = Field(default="", max_length=500)
    application: str = Field(default="", max_length=600)
    basisQuote: str = Field(default="", max_length=300)


class ExplanationPackageResponse(StrictModel):
    explanationBlocks: list[ExplanationBlock] = Field(min_length=1, max_length=8)
    briefExplanation: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=3)
    suggestedTags: list[str] = Field(default_factory=list, max_length=3)
    knowledgePoints: list[str] = Field(default_factory=list, max_length=3)
    evidenceContext: EvidenceContext | None = None
    evidenceExcerpts: list[EvidenceContext] | None = None
    mnemonicSelections: list[MnemonicSelection] = Field(default_factory=list, max_length=2)


class ShortLesson(StrictModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)
    verdict: str = Field(max_length=26)
    core: str
    basis: str
    contrast: tuple[str, str]
    briefExplanation: str = Field(max_length=200)
    tags: list[str] = Field(min_length=1, max_length=3)
    knowledgePoints: list[str] = Field(min_length=1, max_length=2)


class ShortCitation(StrictModel):
    evidenceId: str
    excerpt: str = Field(min_length=4, max_length=200)
    supportsOptions: list[str] = Field(default_factory=list)
    supportPoint: str = Field(default="", max_length=80)
    highlights: list[str] = Field(default_factory=list)


class BookLesson(ShortLesson):
    evidenceExcerpts: list[ShortCitation] = Field(min_length=1, max_length=4)


class BookLessonWithCue(BookLesson):
    mnemonicSelections: list[MnemonicSelection] = Field(default_factory=list, max_length=2)


class ShortLessonWithCue(ShortLesson):
    mnemonicSelections: list[MnemonicSelection] = Field(default_factory=list, max_length=2)


def unpack_lesson(value, model):
    """Accept historical providers, but validate either response contract in full."""
    if "explanationBlocks" in value:
        return ExplanationPackageResponse.model_validate(value).model_dump(exclude_none=True)
    lesson = model.model_validate(value)
    data = lesson.model_dump(exclude_none=True)
    general = not issubclass(model, BookLesson)
    core, basis = data.pop("core"), data.pop("basis")
    row = list(data.pop("contrast"))
    blocks = [] if general else [dict(section="analysis", type="paragraph", title="核心解析", text=core)]
    blocks.append(dict(section="answerBasis", type="paragraph",
                       title="答案与理解（知识补充）" if general else "选项辨析",
                       text=core + "\n" + basis if general else basis))
    blocks.append(dict(section="pitfalls", type="table", title="记忆抓手",
                       columns=["易混点", "关键区别"], rows=[row]))
    verdict = data.pop("verdict")
    result = ExplanationPackageResponse.model_validate(dict(data, explanationBlocks=blocks))
    return {**result.model_dump(exclude_none=True), "_verdict": verdict}


class AnswerPrediction(StrictModel):
    answer: str = Field(max_length=26)
    uncertain: bool
    reason: str = Field(min_length=1, max_length=240)


class TagItem(StrictModel):
    id: str
    tags: list[str] = Field(default_factory=list, max_length=3)
    briefExplanation: str = Field(default="", max_length=200)


class TagBatchResponse(StrictModel):
    items: list[TagItem]


class StudyPoint(StrictModel):
    title: str = Field(min_length=1, max_length=40)
    body: str = Field(min_length=1, max_length=1200)


class StudyPointItem(StrictModel):
    id: str
    studyPoints: list[StudyPoint] | str = Field(default_factory=list)


class StudyPointBatchResponse(StrictModel):
    items: list[StudyPointItem]


class MemoryCard(StrictModel):
    title: str = Field(min_length=1, max_length=60)
    content: str = Field(min_length=1, max_length=2000)
    memoryCue: str = Field(default="", max_length=500)
    contrast: str = Field(default="", max_length=1000)


class MemoryCardItem(StrictModel):
    id: str
    memoryCards: list[MemoryCard] = Field(min_length=1, max_length=3)


class MemoryCardBatchResponse(StrictModel):
    items: list[MemoryCardItem]


class EvidenceSelectionResponse(StrictModel):
    evidenceId: str
    contextSummary: str = Field(default="", max_length=500)
    excerpt: str = Field(default="", max_length=500)
    highlights: list[str] = Field(default_factory=list, max_length=8)


class SubjectSelectionResponse(StrictModel):
    subjects: list[str] = Field(default_factory=list, max_length=3)


class QuestionOrganizeItem(StrictModel):
    id: str = ""
    bank: str = ""
    type: Literal["A1", "A2", "A3", "multiple", "judge", "fill"] = "A1"
    subject: str = ""
    system: str = ""
    difficulty: str = ""
    caseInfo: str = ""
    question: str
    options: list[str] = Field(default_factory=list)
    answer: str | list[list[str]] = ""
    explanation: str = ""
    knowledgePoint: str = ""
    year: str = ""


class QuestionOrganizeResponse(StrictModel):
    items: list[QuestionOrganizeItem]


def instructor_schema(model: type[BaseModel]) -> dict:
    """Use Instructor's schema adapter while retaining raw completions and traces."""
    try:
        import instructor
        adapter = instructor.openai_schema(model)
        return dict(getattr(adapter, "openai_schema"))
    except Exception:
        return model.model_json_schema()


@lru_cache(maxsize=32)
def prompt_schema(model: type[BaseModel]) -> str:
    return json.dumps(instructor_schema(model), ensure_ascii=False, separators=(',', ':'))


@lru_cache(maxsize=32)
def generation_schema(model: type[BaseModel]) -> str:
    """Omit generated display titles, never a property named title or a validation rule."""
    def strip(node):
        if isinstance(node, list):
            return [strip(item) for item in node]
        if not isinstance(node, dict):
            return node
        return {k: strip(v) for k, v in node.items()
                if not (k == 'title' and isinstance(v, str))}
    return json.dumps(strip(json.loads(prompt_schema(model))), ensure_ascii=False, separators=(',', ':'))
