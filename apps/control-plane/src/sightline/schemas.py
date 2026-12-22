from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from .security import LABEL

Label = Annotated[str, Field(pattern=LABEL)]
Hash = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


class ReliabilityEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: Label
    environment: Label = "development"
    version: Label
    event_type: Literal["request", "tool_call", "evaluation", "error", "custom"]
    latency_ms: float | None = Field(default=None, ge=0, le=3600000)
    success: bool | None = None
    evaluation_score: float | None = Field(default=None, ge=0, le=1)
    trace_id: Label | None = None
    attributes: dict[Literal["provider", "region", "tool_name", "error_type"], Label] = Field(
        default_factory=dict
    )
    occurred_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class ReleaseMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p95_latency_ms: float = Field(ge=0, le=3600000)
    error_rate: float = Field(ge=0, le=1)
    evaluation_score: float = Field(ge=0, le=1)
    sample_size: int = Field(ge=1, le=10000000)


class ReleaseEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: Label
    candidate_version: Label
    baseline_version: Label
    metrics: ReleaseMetrics


class Policy(BaseModel):
    name: str
    max_p95_latency_ms: float
    max_error_rate: float
    min_evaluation_score: float
    min_sample_size: int = 20


class CheckResult(BaseModel):
    name: str
    status: Literal["pass", "warn", "fail"]
    observed: float | int
    threshold: float | int
    message: str


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: Label
    version: Label
    symptoms: list[Annotated[str, Field(max_length=256)]] = Field(min_length=1, max_length=20)
    evidence: list[Annotated[str, Field(max_length=256)]] = Field(
        default_factory=list, max_length=30
    )


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


Count = Annotated[int, Field(ge=0, le=1_000_000_000)]


class Profile(Strict):
    feature: Label
    bins: dict[Label, Count] = Field(min_length=2, max_length=64)
    predictions: dict[Label, Count] = Field(min_length=2, max_length=64)

    @model_validator(mode="after")
    def same_population(self):
        total = sum(self.bins.values())
        if not total or total != sum(self.predictions.values()):
            raise ValueError("Histogram counts must cover the same nonempty batch")
        return self


class ModelReference(Strict):
    registry: Label
    version: int = Field(ge=1)
    run_id: Label
    algorithm: Label


class DriftBatch(Strict):
    source: Literal["observed", "controlled_shift"]
    artifact_sha256: Hash
    profile: Profile
    correct: Count | None = None

    @model_validator(mode="after")
    def bounded(self):
        if self.correct is not None and self.correct > sum(self.profile.bins.values()):
            raise ValueError("Too many correct predictions")
        return self


class Manifest(Strict):
    model: ModelReference | None = None
    reference: Profile | None = None
    service: Label
    environment: Label
    version: Label
    artifact_sha256: Hash
    workload_sha256: Hash
    evaluator: Label
    cases: list[Label] = Field(min_length=1, max_length=10000)

    critical_cases: list[Label] | None = Field(default=None, min_length=1, max_length=10000)

    @model_validator(mode="after")
    def coverage(self):
        if self.critical_cases and not set(self.critical_cases) <= set(self.cases):
            raise ValueError("Critical case outside workload")
        return self

    @field_validator("cases", "critical_cases")
    @classmethod
    def canonical(cls, value):
        if value is None:
            return None
        if len(set(value)) != len(value):
            raise ValueError("duplicate cases")
        return sorted(value)


class Observation(Strict):
    tokens: Count | None = None
    cost_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    failure: (
        Literal[
            "mismatch", "format", "missing", "forbidden", "numeric", "custom", "timeout", "error"
        ]
        | None
    ) = None
    cohort: Label | None = None
    case_id: Label
    latency_ms: float = Field(ge=0, le=3600000)
    outcome: Literal["ok", "error", "timeout"]
    quality: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def failed_quality(self):
        if self.failure and self.quality == 1:
            raise ValueError("A failed assertion cannot receive full credit")
        if self.outcome != "ok" and self.quality != 0:
            raise ValueError("Failures require quality zero")
        return self


class Batch(Strict):
    results: list[Observation] = Field(min_length=1, max_length=1000)


class Pair(Strict):
    service: Label
    baseline_run_id: Label
    candidate_run_id: Label


class Limits(Strict):
    required_cases: list[Label] = Field(default_factory=list, max_length=10000)
    max_latency_ms: int | None = Field(default=None, ge=1, le=3600000)
    max_total_tokens: int | None = Field(default=None, ge=0, le=10**13)
    max_cost_usd: float | None = Field(default=None, ge=0, le=10**10)
    max_regressions: int | None = Field(default=None, ge=0, le=10000)
    max_quality_drop: float = Field(default=0.02, ge=0, le=1)
    max_relative_quality_loss: float = Field(default=0.05, ge=0, le=1)
    max_cohort_drop: float = Field(default=0.05, ge=0, le=1)
    min_cohort_samples: int = Field(default=30, ge=1, le=10000)
    required_cohorts: list[Label] = Field(default_factory=list, max_length=64)
    max_drift_js: float = Field(default=0.05, ge=0, le=1)
    max_p95_ms: int = Field(default=2000, ge=1, le=3600000)
    max_p95_increase: float = Field(default=0.2, ge=0, le=10)
    max_error_rate: float = Field(default=0.02, ge=0, lt=1)
    min_quality: float = Field(default=0.90, gt=0, le=1)
    min_samples: int = Field(default=30, ge=30, le=10000)
    max_age_seconds: int = Field(default=86400, ge=60, le=604800)
    availability_target: float = Field(default=0.999, gt=0, lt=1)


class ExceptionNote(Strict):
    reason: Label
    valid_for_seconds: int = Field(ge=60, le=86400)
