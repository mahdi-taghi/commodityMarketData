from datetime import date as dt_date
from typing import Optional
from pydantic import BaseModel, Field, field_validator, ConfigDict


class PriceRecordSchema(BaseModel):
    commodity: str = Field(..., min_length=1, description="Commodity name")
    source: str = Field(..., min_length=1, description="Data source")
    date: dt_date = Field(..., description="Record date")
    price: float = Field(..., gt=0, description="Price must be strictly greater than zero")
    unit: str = Field(..., min_length=1, description="Pricing unit")

    model_config = ConfigDict(from_attributes=True)

    @field_validator("commodity", "source", "unit", mode="before")
    @classmethod
    def normalize_and_validate_strings(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Field must be a string")
        
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Field cannot be empty or whitespace only")
        
        return normalized


class PriceRecordResponse(PriceRecordSchema):
    id: int

    model_config = ConfigDict(from_attributes=True)


class CommodityAveragePriceResponse(BaseModel):
    commodity: str
    average_price: Optional[float] = None
    currency_or_unit: Optional[str] = None
    count: int = 0
