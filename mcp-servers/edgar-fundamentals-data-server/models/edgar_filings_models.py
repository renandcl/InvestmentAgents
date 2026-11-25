from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class InsiderTransactionsParameters(BaseModel):
    ticker: str = Field(..., description="ticker symbol")
    curr_date: str = Field(..., description="last acceptance date, yyyy-mm-dd")

    @field_validator("ticker")
    @classmethod
    def validate_ticker(cls, v: str) -> str:
        v = v.strip().upper()
        if not v:
            raise ValueError("ticker cannot be empty")
        return v

    @field_validator("curr_date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        datetime.strptime(v, "%Y-%m-%d")
        return v
