"""Search configurations: what the active ranking is made of, and how to add one."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class SearchParamsOut(BaseModel):
    strategies: list[str]
    weights: dict[str, float]
    rrf_k: int
    sparse_min_top_score: float
    rerank_candidates: int


class SearchConfigOut(BaseModel):
    version: int
    origin: Literal["env", "growth", "user"] = Field(description="env, growth or user.")
    active: bool
    created_at: datetime | None = None
    activated_at: datetime | None = None
    params: SearchParamsOut
    measures: dict = Field(default_factory=dict,
                           description="What the tuning measured for this configuration.")


class SearchConfigListOut(BaseModel):
    active: SearchConfigOut | None
    configs: list[SearchConfigOut] = Field(description="Newest first.")


class SearchConfigIn(BaseModel):
    """Whatever is left out is inherited from the active configuration;
    `weights` is merged over the active ones."""
    strategies: list[str] | None = None
    weights: dict[str, float] | None = None
    rrf_k: int | None = None
    sparse_min_top_score: float | None = None
    rerank_candidates: int | None = None
    activate: bool = False
