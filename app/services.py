import logging
from typing import Any, Dict, List, Tuple
from pydantic import ValidationError

from app.schemas import PriceRecordSchema

logger = logging.getLogger(__name__)


def format_validation_error(exc: ValidationError) -> str:
    """
    Extract and format a clean, human-readable error string from a Pydantic ValidationError.
    """
    error_messages = []
    for error in exc.errors():
        loc = " -> ".join(str(part) for part in error.get("loc", []))
        msg = error.get("msg", "Invalid value")
        error_messages.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(error_messages)


def validate_records_batch(
    records: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Iterate over raw records, validating each dictionary against PriceRecordSchema.

    Args:
        records: A list of raw dictionaries representing price records.

    Returns:
        A tuple of (accepted_records, rejected_records):
        - accepted_records: List of validated record dicts with normalized values ready for DB insertion.
        - rejected_records: List of dicts containing the raw record and its clean error reason.
    """
    accepted_records: List[Dict[str, Any]] = []
    rejected_records: List[Dict[str, Any]] = []

    for raw_record in records:
        try:
            validated = PriceRecordSchema.model_validate(raw_record)
            accepted_records.append(validated.model_dump())
        except ValidationError as exc:
            clean_reason = format_validation_error(exc)
            rejected_records.append({
                "record": raw_record,
                "reason": clean_reason,
            })

    return accepted_records, rejected_records
