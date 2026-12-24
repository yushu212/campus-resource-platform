"""Shared wire paths and source identities. Clients never supply target resources."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

M2_PATH = "/internal/v1/holds/m2"
M3_PATH = "/internal/v1/holds/m3"


class HoldState(BaseModel):
    id: str
    status: Literal["approved", "cancelled", "in_repair", "accepted"]


class AgentRelease(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=1, max_length=40)
