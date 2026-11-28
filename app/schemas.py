from datetime import date as dt_date
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator, ConfigDict


class PriceRecordSchema(BaseModel):
    commodity: str = Field(..., min_length=1, description="Commodity name")
    source: str = Field(..., min_length=1, description="Data source")
    date: dt_date = Field(..., description="Record date")
    price: float = Field(..., gt=0, allow_inf_nan=False, description="Finite price strictly greater than zero")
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


class RejectedRecord(BaseModel):
    record: Dict[str, Any] = Field(..., description="Raw record that failed validation")
    reason: str = Field(..., description="Specific validation failure reason")


class BatchIngestionResponse(BaseModel):
    total_received: int = Field(..., description="Total number of records sent in the batch")
    accepted_count: int = Field(..., description="Number of valid input records, including duplicates")
    inserted_count: int = Field(..., description="Number of new records stored by this request")
    rejected_records: List[RejectedRecord] = Field(
        default_factory=list,
        description="List of rejected records along with their failure reasons",
    )

