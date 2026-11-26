from datetime import datetime

from pydantic import BaseModel, Field, field_validator


def _ticker(v: str) -> str:
    v = v.strip().upper()
    if not v:
        raise ValueError("ticker cannot be empty")
    return v


def _date(v: str) -> str:
    datetime.strptime(v, "%Y-%m-%d")
    return v


class InsiderTransactionsParameters(BaseModel):
    ticker: str = Field(..., description="ticker symbol")
    curr_date: str = Field(..., description="last acceptance date, yyyy-mm-dd")

    _check_ticker = field_validator("ticker")(_ticker)
    _check_date = field_validator("curr_date")(_date)


class CompanyFilingsParameters(BaseModel):
    ticker: str = Field(..., description="ticker symbol")
    end_date: str = Field(..., description="last acceptance date, yyyy-mm-dd")

    _check_ticker = field_validator("ticker")(_ticker)
    _check_date = field_validator("end_date")(_date)
