# Commodity Market Data Service

A lightweight, reliable service built with **Python**, **FastAPI**, and **PostgreSQL** to ingest, validate, store, query, and analyze commodity market price data.

## Quick Start

With Python 3.10+ and Docker Compose installed, run these commands from the repository root.

```sh
docker compose up -d
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
docker compose exec -T db pg_isready -h 127.0.0.1 -U postgres -d commodity_db &&
  python -m uvicorn app.main:app --port 8000
```

If PostgreSQL is still starting, rerun the last command after it is ready. Then open [Swagger UI](http://localhost:8000/docs) or check the running API from a second terminal.

```sh
curl -fsS http://localhost:8000/health
```

See [Try the API](#try-the-api) for an example that stores and queries a price.

---

## Table of Contents

- [Project Overview](#project-overview)
- [Architecture & Directory Structure](#architecture--directory-structure)
- [Key Technical Decisions](#key-technical-decisions)
- [Duplicate Prevention & Idempotency](#duplicate-prevention--idempotency)
- [Database Transactions & Consistency](#database-transactions--consistency)
- [API Endpoints](#api-endpoints)
- [How to Run the Project](#how-to-run-the-project)
- [Try the API](#try-the-api)
- [Running Tests](#running-tests)
- [License](#license)

---

## Project Overview

The service handles commodity price records formatted as:

```json
{
  "commodity": "Iron Ore",
  "source": "Source-A",
  "date": "2026-08-25",
  "price": 102.5,
  "unit": "USD/ton"
}
```

Key capabilities:
1. **Batch Ingestion**: Accepts lists of records, validates each row independently, and persists all valid records in a single database transaction.
2. **Data Retrieval**: Retrieves stored price records for a commodity with optional filtering by `source`, `start_date`, and `end_date`.
3. **Analytics**: Computes the average price and record count of a commodity directly within PostgreSQL with support for filtering by `unit`, `source`, and date range.
4. **Resilience & Idempotency**: Prevents duplicates across multiple submissions and guarantees rollback on persistence failures.

---

## Architecture & Directory Structure

```text
commodityMarketData/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI application entrypoint and lifespan lifecycle
│   ├── api.py               # API route controllers (ingestion, retrieval, analytics)
│   ├── db.py                # Database connection, engine, and session dependency
│   ├── models.py            # SQLAlchemy ORM models and constraints
│   ├── schemas.py           # Pydantic schemas, field validators, and response models
│   └── services.py          # Business logic and row-level batch validation
├── tests/
│   ├── __init__.py
│   ├── test_api.py          # Unit tests with mocked DB sessions (failures, validation, error codes)
│   └── test_retrieval_and_analytics.py  # End-to-end integration tests using in-memory database
├── docker-compose.yml       # PostgreSQL database container configuration
├── requirements.txt         # Project runtime and development dependencies
└── README.md
```

### Layered Architecture
- **Router / Controller Layer (`app/api.py`)**: Defines HTTP routes, parses query parameters, handles status codes, and translates database exceptions.
- **Service Layer (`app/services.py`)**: Encapsulates business logic such as independent record validation and error reporting.
- **Data Access & Model Layer (`app/models.py`, `app/db.py`)**: Manages SQLAlchemy ORM mapping, composite indexes, and database session lifecycles.
- **Validation Layer (`app/schemas.py`)**: Uses Pydantic v2 for data parsing, type casting, string normalization, and range validation.

---

## Key Technical Decisions

1. **Row-Level Batch Validation over All-or-Nothing 422 Rejection**:
   Instead of letting FastAPI automatically fail the entire request with an HTTP 422 if a single record in a 1,000-record batch is malformed, we perform row-level validation using `validate_records_batch`. Valid records are accepted and persisted, while rejected records are returned with actionable error details (`loc` and message).

2. **In-Database Aggregations (`func.avg`, `func.count`)**:
   Analytics (average price calculations) are executed natively at the PostgreSQL query engine level rather than pulling all rows into Python memory. This drastically reduces network I/O, memory footprint, and CPU overhead.

3. **String Normalization**:
   Commodity names, sources, and units are trimmed and converted to lowercase upon ingestion and querying (`"Iron Ore"` -> `"iron ore"`), ensuring reliable searches and preventing case-sensitive duplication.

4. **Composite Indexing (`ix_commodity_date`)**:
   Querying and filtering by commodity and date range is optimized using a composite B-Tree index on `(commodity, date)`.

---

## Duplicate Prevention & Idempotency

- **Composite Unique Constraint**:
  The database enforces uniqueness on `(commodity, source, date)` through the `uq_commodity_source_date` constraint on `price_records`. A single source cannot provide conflicting prices for the same commodity on the same date.
- **`ON CONFLICT ... DO NOTHING`**:
  Bulk insertions use PostgreSQL's `insert(...).on_conflict_do_nothing(index_elements=["commodity", "source", "date"])`.
- **First Writer Wins**:
  If identical records exist within the same batch or if the same batch is submitted multiple times, the operation is completely idempotent: already existing records are safely ignored, no duplicate rows are inserted, and no database errors occur.

---

## Database Transactions & Consistency

- Every batch ingestion is executed within an explicit database transaction:
  ```python
  try:
      db.execute(stmt)
      db.commit()
  except Exception as exc:
      db.rollback()
      raise HTTPException(
          status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
          detail="A database error occurred while processing the batch. The transaction was rolled back."
      )
  ```
- **Atomicity Guarantee**: If a database error occurs (e.g., connection interruption, storage exhaustion, or constraint violation), `db.rollback()` is invoked immediately. The database is never left in a partially inserted or inconsistent state.

---

## API Endpoints

### 1. Ingest Records
`POST /records/`
- **Request Body**: Array of price record objects.
- **Status**: `201 Created`
- **Response**:
  ```json
  {
    "total_received": 2,
    "accepted_count": 1,
    "inserted_count": 1,
    "rejected_records": [
      {
        "record": {"commodity": "copper", "source": "feed", "date": "2026-08-25", "price": -5, "unit": "usd/ton"},
        "reason": "price: Input should be greater than 0"
      }
    ]
  }
  ```

The service accepts finite prices greater than zero. `accepted_count` includes every valid input row, including duplicates. `inserted_count` counts the new rows stored by this request.

### 2. Retrieve Commodity Records
`GET /records/{commodity}`
- **Path Param**: `commodity` (e.g. `copper`)
- **Query Params**:
  - `source` (optional): Filter by data source (e.g. `source-a`)
  - `start_date` (optional): Filter records on or after `YYYY-MM-DD`
  - `end_date` (optional): Filter records on or before `YYYY-MM-DD`
- **Response**: List of price records matching the criteria (returns `404` if the commodity does not exist; returns `[]` if the commodity exists but filters match no records).

### 3. Calculate Average Price
`GET /records/{commodity}/average`
- **Path Param**: `commodity` (e.g. `copper`)
- **Query Params**:
  - `unit`: Pricing unit filter (e.g. `usd/ton`). If the matching rows span multiple units, the service returns HTTP 400 and asks for this filter.
  - `source` (optional): Filter by source
  - `start_date` / `end_date` (optional): Date range
- **Response**:
  ```json
  {
    "commodity": "copper",
    "average_price": 115.0,
    "currency_or_unit": "usd/ton",
    "count": 4
  }
  ```

### 4. Health Check
`GET /health`
- **Response**: `{"status": "ok"}`

---

## How to Run the Project

### Prerequisites
- Python 3.10+
- Docker and Docker Compose (for PostgreSQL)

### 1. Start PostgreSQL with Docker
```bash
docker compose up -d
```
This starts PostgreSQL on port `5432` with database `commodity_db`.

### 2. Set Up Virtual Environment & Dependencies
```bash
# Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Configure Database URL (Optional)
The application defaults to:
```bash
export DATABASE_URL="postgresql+psycopg2://postgres:postgrespassword@localhost:5432/commodity_db"
```

### 4. Start the Application
```bash
uvicorn app.main:app --reload --port 8000
```
- Interactive API Docs (Swagger UI): [http://localhost:8000/docs](http://localhost:8000/docs)
- Alternative Docs (ReDoc): [http://localhost:8000/redoc](http://localhost:8000/redoc)

---

## Try the API

Run these commands against a fresh local database after starting the application.

```bash
curl -sS -X POST http://localhost:8000/records/ \
  -H 'Content-Type: application/json' \
  -d '[{"commodity":"Iron Ore","source":"Demo","date":"2026-08-25","price":102.5,"unit":"USD/ton"}]'
# {"total_received":1,"accepted_count":1,"inserted_count":1,"rejected_records":[]}

curl -sS 'http://localhost:8000/records/iron%20ore/average?unit=usd%2Fton'
# {"commodity":"iron ore","average_price":102.5,"currency_or_unit":"usd/ton","count":1}
```

Repeat the POST to see `inserted_count` drop to zero.

## Running Tests

Run the full automated test suite with `pytest`:

```bash
pytest -v
```

The test suite covers:
- Valid and invalid record parsing and batch separation
- Persistence failure and transaction rollback verification
- Commodity price retrieval and query parameter filtering
- Native database aggregation for average price calculation
- Duplicate input in the same batch
- Submitting the same data multiple times (idempotency)

## License

[MIT](LICENSE)
