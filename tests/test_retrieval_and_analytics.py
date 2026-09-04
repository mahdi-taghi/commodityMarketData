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


def test_get_commodity_average_price_overall():
    response = client.get("/records/copper/average")
    assert response.status_code == 200
    data = response.json()
    assert data["commodity"] == "copper"
    assert data["count"] == 4
    # (100 + 110 + 120 + 130) / 4 = 115.0
    assert data["average_price"] == 115.0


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
