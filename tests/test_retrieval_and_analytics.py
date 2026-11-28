import pytest
from datetime import date
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.db import Base, get_db
from app.models import PriceRecord

# Use in-memory SQLite for fast, isolated API tests
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_database():
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    db.query(PriceRecord).delete()

    # Seed sample data for testing
    sample_records = [
        PriceRecord(commodity="copper", source="source-a", date=date(2026, 8, 1), price=100.0, unit="usd/ton"),
        PriceRecord(commodity="copper", source="source-a", date=date(2026, 8, 15), price=110.0, unit="usd/ton"),
        PriceRecord(commodity="copper", source="source-b", date=date(2026, 8, 20), price=120.0, unit="usd/ton"),
        PriceRecord(commodity="copper", source="source-b", date=date(2026, 9, 1), price=130.0, unit="usd/kg"),
        PriceRecord(commodity="gold", source="source-a", date=date(2026, 8, 10), price=2000.0, unit="usd/oz"),
    ]
    db.add_all(sample_records)
    db.commit()
    db.close()
    yield
    Base.metadata.drop_all(bind=engine)


def test_database_has_ix_commodity_date_index():
    """Verify that ix_commodity_date index exists on PriceRecord table."""
    index_names = [idx.name for idx in PriceRecord.__table__.indexes]
    assert "ix_commodity_date" in index_names


def test_get_commodity_records_success():
    response = client.get("/records/copper")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 4
    assert data[0]["date"] == "2026-08-01"
    assert data[3]["date"] == "2026-09-01"


def test_get_commodity_records_filter_source():
    response = client.get("/records/copper?source=source-a")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 2
    for r in data:
        assert r["source"] == "source-a"


def test_get_commodity_records_filter_date_range():
    response = client.get("/records/copper?start_date=2026-08-05&end_date=2026-08-25")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 2
    dates = [r["date"] for r in data]
    assert dates == ["2026-08-15", "2026-08-20"]


def test_get_commodity_records_invalid_date_range():
    response = client.get("/records/copper?start_date=2026-09-01&end_date=2026-08-01")
    assert response.status_code == 400
    assert "start_date cannot be greater than end_date" in response.json()["detail"]


def test_get_commodity_records_not_found():
    response = client.get("/records/nonexistent")
    assert response.status_code == 404
    assert "Commodity 'nonexistent' not found" in response.json()["detail"]


def test_get_commodity_records_empty_result_when_commodity_exists():
    """When commodity exists but filter yields no records, return empty list [] with 200 OK."""
    response = client.get("/records/copper?start_date=2025-01-01&end_date=2025-01-10")
    assert response.status_code == 200
    assert response.json() == []


def test_get_commodity_average_price_requires_unit_for_mixed_units():
    response = client.get("/records/copper/average")
    assert response.status_code == 400
    assert "unit query parameter" in response.json()["detail"]


@pytest.mark.parametrize("price", ["Infinity", "-Infinity", "NaN", "1e999"])
def test_ingestion_rejects_nonfinite_prices(price):
    record = dict(commodity="tin", source="source-a", date="2026-08-15", unit="usd/ton")
    response = client.post("/records/", json=[dict(record, price=price), dict(record, price=100)])
    assert response.status_code == 201
    report = response.json()
    assert report["accepted_count"] == report["inserted_count"] == 1
    assert report["rejected_records"][0]["record"]["price"] == price
    assert client.get("/records/tin").json()[0]["price"] == 100


def test_get_commodity_average_price_with_unit_filter():
    response = client.get("/records/copper/average?unit=usd/ton")
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 3
    # (100 + 110 + 120) / 3 = 110.0
    assert data["average_price"] == 110.0
    assert data["currency_or_unit"] == "usd/ton"


def test_get_commodity_average_price_with_source_filter():
    response = client.get("/records/copper/average?source=source-a")
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2
    # (100 + 110) / 2 = 105.0
    assert data["average_price"] == 105.0
    assert data["currency_or_unit"] == "usd/ton"


def test_get_commodity_average_price_with_date_range():
    response = client.get("/records/copper/average?start_date=2026-08-01&end_date=2026-08-15")
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2
    assert data["average_price"] == 105.0


def test_get_commodity_average_price_invalid_date_range():
    response = client.get("/records/copper/average?start_date=2026-09-01&end_date=2026-08-01")
    assert response.status_code == 400
    assert "start_date cannot be greater than end_date" in response.json()["detail"]


def test_get_commodity_average_price_commodity_not_found():
    response = client.get("/records/silver/average")
    assert response.status_code == 404
    assert "Commodity 'silver' not found" in response.json()["detail"]


def test_get_commodity_average_price_filter_matches_none():
    response = client.get("/records/copper/average?start_date=2020-01-01&end_date=2020-01-10")
    assert response.status_code == 404
    assert "No matching records found" in response.json()["detail"]


# ============================================================================
# Duplicate Prevention & Idempotency Integration Tests
# ============================================================================

def test_ingestion_with_duplicate_input_in_same_batch():
    """
    Submitting a batch containing duplicate records (same commodity, source, date)
    must succeed idempotently and persist only one unique record in the database.
    """
    payload = [
        {"commodity": "Iron Ore", "source": "Source-A", "date": "2026-08-25", "price": 102.5, "unit": "USD/ton"},
        {"commodity": "Iron Ore", "source": "Source-A", "date": "2026-08-25", "price": 102.5, "unit": "USD/ton"},
    ]
    response = client.post("/records/", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["total_received"] == 2
    assert data["inserted_count"] == 1
    assert data["accepted_count"] == 2
    assert data["rejected_records"] == []

    # Verify database persistence: exactly 1 record stored
    db = TestingSessionLocal()
    records = db.query(PriceRecord).filter(PriceRecord.commodity == "iron ore").all()
    assert len(records) == 1
    assert records[0].price == 102.5
    db.close()


def test_submitting_same_data_more_than_once_is_idempotent():
    """
    Submitting identical data multiple times across separate requests must not create
    duplicate rows and must maintain database consistency.
    """
    payload = [
        {"commodity": "Zinc", "source": "LME", "date": "2026-08-28", "price": 2850.0, "unit": "USD/ton"}
    ]

    # First submission
    res1 = client.post("/records/", json=payload)
    assert res1.status_code == 201

    db = TestingSessionLocal()
    count1 = db.query(PriceRecord).filter(PriceRecord.commodity == "zinc").count()
    assert count1 == 1

    # Second submission (identical data)
    res2 = client.post("/records/", json=payload)
    assert res2.status_code == 201
    assert res2.json()["accepted_count"] == 1
    assert res2.json()["inserted_count"] == 0

    count2 = db.query(PriceRecord).filter(PriceRecord.commodity == "zinc").count()
    assert count2 == 1  # No duplicate record created
    db.close()

