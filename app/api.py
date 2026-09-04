import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import PriceRecord
from app.schemas import (
    PriceRecordSchema,
    PriceRecordResponse,
    CommodityAveragePriceResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/records", tags=["Records"])


@router.post(
    "/",
    status_code=status.HTTP_201_CREATED,
    summary="Ingest batch price records",
)
def create_records(
    records: List[Dict[str, Any]],
    db: Session = Depends(get_db),
):
    """
    Ingest a batch of commodity price records with row-level validation
    and idempotent PostgreSQL insertion.
    """
    accepted_records: List[Dict[str, Any]] = []
    rejected_records: List[Dict[str, Any]] = []

    # 1. Validation Loop: validate each record independently
    for index, raw_record in enumerate(records):
        try:
            validated = PriceRecordSchema.model_validate(raw_record)
            accepted_records.append(validated.model_dump())
        except ValidationError as exc:
            rejected_records.append({
                "index": index,
                "record": raw_record,
                "errors": exc.errors(),
            })

    # 2. Database Execution & Idempotency
    # If there are accepted records, insert them using PostgreSQL ON CONFLICT DO NOTHING
    if accepted_records:
        stmt = insert(PriceRecord).values(accepted_records)
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["commodity", "source", "date"]
        )

        try:
            db.execute(stmt)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception("Database error occurred during batch ingestion: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="A database error occurred while processing the batch. The transaction was rolled back.",
            ) from exc

    return {
        "total_received": len(records),
        "accepted_count": len(accepted_records),
        "rejected_count": len(rejected_records),
        "rejected_records": rejected_records,
    }


@router.get(
    "/{commodity}",
    response_model=List[PriceRecordResponse],
    summary="Retrieve price records for a commodity",
)
def get_commodity_records(
    commodity: str,
    source: Optional[str] = Query(None, description="Filter by source"),
    db: Session = Depends(get_db),
):
    """
    Retrieve price records for a specific commodity.
    Normalizes the commodity search term to match stored records.
    Optionally filters by source.
    """
    # 1. Search Input Normalization
    normalized_commodity = commodity.strip().lower()

    stmt = (
        select(PriceRecord)
        .where(PriceRecord.commodity == normalized_commodity)
        .order_by(PriceRecord.date.asc())
    )

    if source is not None:
        stmt = stmt.where(PriceRecord.source == source.strip().lower())

    records = db.scalars(stmt).all()

    # 2. 404 Error Handling: Commodity not found or no matching records
    if not records:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Commodity '{normalized_commodity}' not found",
        )

    return records


@router.get(
    "/{commodity}/average",
    response_model=CommodityAveragePriceResponse,
    summary="Get average price for a commodity",
)
def get_commodity_average_price(
    commodity: str,
    db: Session = Depends(get_db),
):
    """
    Calculate and return the average price for a specific commodity
    using native PostgreSQL aggregation at the database engine level.
    """
    # 1. Search Input Normalization
    normalized_commodity = commodity.strip().lower()

    # 2. Database-Level Analytics (PostgreSQL): compute AVG and COUNT directly in DB
    stmt = select(
        func.avg(PriceRecord.price).label("average_price"),
        func.count(PriceRecord.id).label("count"),
    ).where(PriceRecord.commodity == normalized_commodity)

    result = db.execute(stmt).one()
    avg_price, count = result.average_price, result.count

    # 3. 404 Error Handling: No records found (count is 0 or average is None)
    if avg_price is None or count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Commodity '{normalized_commodity}' not found",
        )

    return CommodityAveragePriceResponse(
        commodity=normalized_commodity,
        average_price=round(float(avg_price), 2),
        count=count,
    )
