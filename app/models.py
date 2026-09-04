from sqlalchemy import Column, Integer, String, Float, Date, UniqueConstraint, Index
from app.db import Base


class PriceRecord(Base):
    __tablename__ = "price_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    commodity = Column(String, nullable=False)
    source = Column(String, nullable=False)
    date = Column(Date, nullable=False)
    price = Column(Float, nullable=False)
    unit = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint("commodity", "source", "date", name="uq_commodity_source_date"),
        Index("ix_commodity_date", "commodity", "date"),
    )
