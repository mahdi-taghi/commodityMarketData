from datetime import date as dt_date
import logging
from typing import Any, Dict, List, Optional, overload
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from app.db import get_db
from app.models import PriceRecord
from app.schemas import (
    PriceRecordResponse,
    CommodityAveragePriceResponse,
    BatchIngestionResponse,
)
from app.services import validate_records_batch

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/records", tags=["Records"])


@overload
def _normalize(value: str) -> str: ...
@overload
def _normalize(value: None) -> None: ...
@overload
def _normalize(value: Optional[str]) -> Optional[str]: ...
def _normalize(value: Optional[str]) -> Optional[str]:
    return value.strip().lower() if value is not None else None


def _validate_date_range(start_date: Optional[dt_date], end_date: Optional[dt_date]) -> None:
    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="start_date cannot be greater than end_date",
        )


def _ensure_commodity_exists(db: Session, normalized_commodity: str) -> None:
    exists_stmt = (
        select(PriceRecord.id)
        .where(PriceRecord.commodity == normalized_commodity)
        .limit(1)
    )
    if db.scalar(exists_stmt) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Commodity '{normalized_commodity}' not found",
        )


def _apply_filters(
    query: Select,
    source: Optional[str] = None,
    unit: Optional[str] = None,
    start_date: Optional[dt_date] = None,
    end_date: Optional[dt_date] = None,
) -> Select:
    if source is not None:
        query = query.where(PriceRecord.source == _normalize(source))
    if unit is not None:
        query = query.where(PriceRecord.unit == _normalize(unit))
    if start_date is not None:
        query = query.where(PriceRecord.date >= start_date)
    if end_date is not None:
        query = query.where(PriceRecord.date <= end_date)
    return query


@router.post(
    "/",
    response_model=BatchIngestionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest batch price records",
)
def ingest_records(
    payload: List[Dict[str, Any]],
    db: Session = Depends(get_db),
) -> BatchIngestionResponse:
    """
    Ingest a batch of commodity price records.

    1. Row-level validation using `validate_records_batch` to prevent 422 auto-rejection.
    2. Idempotent bulk insertion with PostgreSQL ON CONFLICT DO NOTHING (First Writer Wins).
    3. Strict transaction isolation: rolls back immediately on DB error to avoid partial saves.
    4. Returns a detailed report of received, accepted, and rejected records.
    """
    # 1. Validation Helper: separate valid items from rejected ones
    accepted_records, rejected_records = validate_records_batch(payload)

    # 2. Database Execution & Idempotency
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

    return BatchIngestionResponse(
        total_received=len(payload),
        accepted_count=len(accepted_records),
        rejected_records=rejected_records,
    )


# Backward compatibility alias
create_records = ingest_records


@router.get(
    "/{commodity}",
    response_model=List[PriceRecordResponse],
    summary="Retrieve price records for a commodity",
)
def get_commodity_records(
    commodity: str,
    source: Optional[str] = Query(None, description="Filter by source"),
    start_date: Optional[dt_date] = Query(None, description="Filter records on or after this date (YYYY-MM-DD)"),
    end_date: Optional[dt_date] = Query(None, description="Filter records on or before this date (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
):
    """
    Retrieve price records for a specific commodity.
    Normalizes the commodity search term to match stored records.
    Optionally filters by source and date range (start_date to end_date).
    Returns 404 only if the commodity does not exist in the database.
    If the commodity exists but no records match the applied filters, returns an empty list [].
    """
    _validate_date_range(start_date, end_date)

    # 1. Search Input Normalization
    normalized_commodity = _normalize(commodity)

    # 2. Check if commodity exists in database
    _ensure_commodity_exists(db, normalized_commodity)

    # 3. Query with filters
    stmt = (
        select(PriceRecord)
        .where(PriceRecord.commodity == normalized_commodity)
    )
    stmt = _apply_filters(stmt, source=source, start_date=start_date, end_date=end_date)
    stmt = stmt.order_by(PriceRecord.date.asc())
    records = db.scalars(stmt).all()

    return records


@router.get(
    "/{commodity}/average",
    response_model=CommodityAveragePriceResponse,
    summary="Get average price for a commodity",
)
def get_commodity_average_price(
    commodity: str,
    source: Optional[str] = Query(None, description="Filter by source"),
    unit: Optional[str] = Query(None, description="Filter by pricing unit (e.g. usd/ton)"),
    start_date: Optional[dt_date] = Query(None, description="Filter records on or after this date (YYYY-MM-DD)"),
    end_date: Optional[dt_date] = Query(None, description="Filter records on or before this date (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
):
    """
    Calculate and return the average price for a specific commodity
    using native PostgreSQL aggregation at the database engine level.
    Optionally filters by source, unit, and date range.
    """
    _validate_date_range(start_date, end_date)

    # 1. Search Input Normalization
    normalized_commodity = _normalize(commodity)

    # 2. Check if commodity exists in database
    _ensure_commodity_exists(db, normalized_commodity)

    # 3. Database-Level Analytics: compute AVG and COUNT directly in DB with filters
    stmt = select(
        func.avg(PriceRecord.price).label("average_price"),
        func.count(PriceRecord.id).label("count"),
    ).where(PriceRecord.commodity == normalized_commodity)
    stmt = _apply_filters(
        stmt, source=source, unit=unit, start_date=start_date, end_date=end_date
    )

    result = db.execute(stmt).one()
    avg_price, count = result.average_price, result.count

    # 4. If no records matched the filters
    if avg_price is None or count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No matching records found for commodity '{normalized_commodity}' with given filters",
        )

    # 5. Determine currency_or_unit in response
    normalized_unit = _normalize(unit)
    if not normalized_unit:
        # Check if all matching records share the same unit
        unit_query = select(PriceRecord.unit).where(
            PriceRecord.commodity == normalized_commodity
        )
        unit_query = _apply_filters(
            unit_query, source=source, start_date=start_date, end_date=end_date
        )

        distinct_units = db.scalars(unit_query.distinct()).all()
        if len(distinct_units) == 1:
            normalized_unit = distinct_units[0]

    return CommodityAveragePriceResponse(
        commodity=normalized_commodity,
        average_price=round(float(avg_price), 2),
        currency_or_unit=normalized_unit,
        count=count,
    )


