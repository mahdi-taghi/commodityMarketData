import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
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
    
    TODO: Add filtering (e.g., date ranges, pagination) and query logic here.
    """
    # Placeholder: Core query logic will go here
    return []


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
    Calculate and return the average price for a specific commodity.
    
    TODO: Add aggregation logic and unit normalization checks here.
    """
    # Placeholder: Core aggregation logic will go here
    return CommodityAveragePriceResponse(
        commodity=commodity,
        average_price=None,
        count=0,
    )
