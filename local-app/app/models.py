from typing import Literal
from pydantic import BaseModel, Field, ConfigDict

class Citation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    document_id: str
    clause_id: str
    quote: str = Field(min_length=3, max_length=4000)

class Finding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=3, max_length=240)
    category: Literal['нарушение', 'на согласование', 'допустимо', 'нужны данные']
    explanation: str = Field(min_length=5, max_length=4000)
    contract: Citation
    evidence: list[Citation] = Field(max_length=8)
    suggestion: str = Field(default='', max_length=3000)
    decision: Literal['pending', 'accepted', 'rejected'] = 'pending'

class RuleCheck(BaseModel):
    id: str
    requirement: str
    status: Literal['соответствует', 'расхождение', 'недостаточно данных', 'не проверено']
    basis: Citation
    evidence: Citation | None = None
    explanation: str = ''

class ReviewResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    summary: str = Field(min_length=3, max_length=5000)
    findings: list[Finding] = Field(max_length=200)
    rule_checks: list[RuleCheck] = Field(default_factory=list)
    reviewed_clause_ids: list[str]
    limitations: list[str] = Field(max_length=100)

class ProtocolTemplate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    heading: str = Field(default='Протокол разногласий', min_length=3, max_length=160)
    reference: str = Field(default='', max_length=240)
    introduction: str = Field(default='', max_length=2000)
    signatures: bool = True


class Decisions(BaseModel):
    revision: int
    findings: list[Finding] = Field(max_length=200)
    lawyer_note: str = Field(default='', max_length=5000)
    manual_checks: dict[str, str] | None = Field(default=None, max_length=400)
    protocol: ProtocolTemplate | None = None
    corrections: dict[str, Literal['pending', 'fixed', 'open']] | None = None

DEFAULT_REVIEW_TOKENS = 96000


class StartReview(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    contract_id: str = Field(min_length=1)
    template_id: str = Field(min_length=1)
    policy_id: str = Field(min_length=1)
    additional_policy_ids: list[str] = Field(default_factory=list, max_length=4)
    previous_task_id: str | None = None
    previous_revision: int | None = None
    specification_id: str | None = None
    supplier_id: str | None = None
    model: str = Field(default='', max_length=120)
    mode: Literal['gigachat', 'demo'] = 'gigachat'
    max_steps: int = Field(default=18, ge=2, le=40)
    max_tokens: int = Field(default=DEFAULT_REVIEW_TOKENS, ge=5000, le=250000)

class Revision(BaseModel):
    revision: int
