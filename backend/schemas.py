"""Validare strictă a payload-urilor MQTT (pydantic). Mesajele invalide sunt numărate și logate."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from common import SPOT_ID_PATTERN


class StatusMsg(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    spot_id: str = Field(pattern=SPOT_ID_PATTERN)
    seq: int = Field(ge=1)
    ts: float = Field(gt=0)
    occupied: bool


class AckMsg(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    spot_id: str = Field(pattern=SPOT_ID_PATTERN)
    cmd_id: str = Field(min_length=1, max_length=64)
    ts: float = Field(gt=0)
    status: str = Field(max_length=32)


class CmdMsg(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    cmd_id: str = Field(min_length=1, max_length=64)
    action: str = Field(pattern="^open$")
    ts: float = Field(gt=0)
