import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Credentials(StrictModel):
    email: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def email_format(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter a valid email address")
        return value


class Holding(StrictModel):
    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Z0-9&_.-]+$")
    exchange: Literal["NSE", "BSE"] = "NSE"
    quantity: float = Field(gt=0, le=1e9)
    average_price: float | None = Field(default=None, ge=0, le=1e9)
    last_price: float | None = Field(default=None, ge=0, le=1e9)
    sector: str = Field(default="Unclassified", max_length=80)


class ImportRequest(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    csv: str = Field(min_length=1, max_length=1_000_000)


class ChatRequest(StrictModel):
    message: str = Field(min_length=1, max_length=6000)
    conversation_id: str | None = Field(default=None, max_length=64)


class MessageFeedback(StrictModel):
    rating: Literal["up", "down"] | None


class AlertInput(StrictModel):
    symbol: str = Field(pattern=r"^[A-Z0-9&_.-]{1,32}$")
    exchange: Literal["NSE", "BSE"] = "NSE"
    condition: Literal["above", "below"]
    target_price: float = Field(gt=0, le=1e9)


class LinkCode(StrictModel):
    code: str = Field(pattern=r"^\d{6}$")


class OpenAlgoConnection(StrictModel):
    base_url: str = Field(min_length=8, max_length=1000)
    api_key: str = Field(min_length=8, max_length=512, repr=False)


class ClientTelemetry(StrictModel):
    event: Literal["chat.connection_failed", "chat.stream_incomplete"]
    error_type: Literal["TypeError", "NetworkError", "Error", "Other"] = "Other"
    stage: Literal["connect", "stream", "device"]
    request_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    run_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
