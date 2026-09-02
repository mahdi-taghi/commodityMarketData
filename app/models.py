from sqlalchemy import Column, Integer, String, Numeric, Date, UniqueConstraint
from app.db import Base


class PriceRecord(Base):
    __tablename__ = "price_records"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    commodity = Column(String, nullable=False, index=True)
    source = Column(String, nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    price = Column(Numeric(precision=12, scale=4), nullable=False)
    unit = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint("commodity", "source", "date", name="uq_commodity_source_date"),
    )
