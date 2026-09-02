from datetime import date
from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, ConfigDict


class PriceRecordBase(BaseModel):
    commodity: str
    source: str
    date: date
    price: Decimal
    unit: str


class PriceRecordCreate(PriceRecordBase):
    pass


class PriceRecordResponse(PriceRecordBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class CommodityAveragePriceResponse(BaseModel):
    commodity: str
    average_price: Optional[Decimal] = None
    currency_or_unit: Optional[str] = None
    count: int = 0
