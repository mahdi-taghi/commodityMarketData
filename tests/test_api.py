import pytest
from datetime import date
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.db import get_db
from app.models import PriceRecord


@pytest.fixture
def mock_db():
    """Create an isolated MagicMock representing a SQLAlchemy Session."""
    db = MagicMock(spec=Session)
    return db


@pytest.fixture
def client(mock_db):
    """
    TestClient fixture with FastAPI dependency_overrides for get_db.
    Preserves and restores any pre-existing override to guarantee test isolation across modules.
    """
    previous_override = app.dependency_overrides.get(get_db)

    def _override_get_db():
        yield mock_db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app)
    yield test_client

    if previous_override is not None:
        app.dependency_overrides[get_db] = previous_override
    else:
        app.dependency_overrides.pop(get_db, None)


# ============================================================================
# 1. Ingestion Endpoint Tests (POST /records/)
# ============================================================================

class TestBatchIngestion:
    def test_valid_and_invalid_batch_separation(self, client, mock_db):
        """
        Send a mixed payload containing valid records, negative prices, empty/whitespace
        fields, and invalid date formats.
        Assert:
          - HTTP 201 Created status (not a global 422 Unprocessable Entity).
          - accepted_count and rejected_records are correctly separated.
          - rejected_records contains the raw record and detailed validation reasons.
          - Database execute and commit are called for valid records.
        """
        payload = [
            # Valid Record 1
            {
                "commodity": "Gold",
                "source": "Bloomberg",
                "date": "2026-09-01",
                "price": 2500.50,
                "unit": "USD/oz",
            },
            # Invalid Record 1: Negative Price
            {
                "commodity": "Silver",
                "source": "Reuters",
                "date": "2026-09-01",
                "price": -15.00,
                "unit": "usd/oz",
            },
            # Invalid Record 2: Empty / whitespace commodity string
            {
                "commodity": "   ",
                "source": "Bloomberg",
                "date": "2026-09-01",
                "price": 100.00,
                "unit": "usd/ton",
            },
            # Invalid Record 3: Invalid Date format and missing unit
            {
                "commodity": "Copper",
                "source": "COMEX",
                "date": "invalid-date-string",
                "price": 9500.00,
            },
            # Valid Record 2
            {
                "commodity": "Crude Oil",
                "source": "NYMEX",
                "date": "2026-09-02",
                "price": 78.25,
                "unit": "usd/barrel",
            },
        ]

        response = client.post("/records/", json=payload)

        assert response.status_code == 201
        data = response.json()

        assert data["total_received"] == 5
        assert data["accepted_count"] == 2
        assert len(data["rejected_records"]) == 3

        # Verify failure reasons in rejected records
        reasons_text = " ".join([r["reason"] for r in data["rejected_records"]])
        assert "greater than 0" in reasons_text
        assert "commodity" in reasons_text
        assert "date" in reasons_text

        # Verify DB interactions: execute & commit called for accepted records
        mock_db.execute.assert_called_once()
        mock_db.commit.assert_called_once()
        mock_db.rollback.assert_not_called()

    def test_all_invalid_records_batch_does_not_call_db(self, client, mock_db):
        """
        When all records fail validation, returns 201 with accepted_count=0
        without invoking DB execute or commit.
        """
        payload = [
            {"commodity": "", "source": "src", "date": "2026-09-01", "price": 10.0, "unit": "usd"},
            {"commodity": "gold", "source": "src", "date": "2026-09-01", "price": -50.0, "unit": "usd"},
        ]

        response = client.post("/records/", json=payload)

        assert response.status_code == 201
        data = response.json()
        assert data["total_received"] == 2
        assert data["accepted_count"] == 0
        assert len(data["rejected_records"]) == 2

        mock_db.execute.assert_not_called()
        mock_db.commit.assert_not_called()
        mock_db.rollback.assert_not_called()

    def test_transactional_rollback_on_commit_failure(self, client, mock_db):
        """
        Inject side_effect=Exception into db.commit().
        Assert:
          - db.rollback() is explicitly called.
          - HTTP 500 Internal Server Error is raised.
          - Error detail indicates database failure and rollback to prevent partial persistence.
        """
        mock_db.commit.side_effect = Exception("Database connection lost during commit")

        payload = [
            {
                "commodity": "Platinum",
                "source": "Reuters",
                "date": "2026-09-01",
                "price": 980.00,
                "unit": "usd/oz",
            }
        ]

        response = client.post("/records/", json=payload)

        assert response.status_code == 500
        assert "rolled back" in response.json()["detail"].lower()
        mock_db.execute.assert_called_once()
        mock_db.commit.assert_called_once()
        mock_db.rollback.assert_called_once()

    def test_transactional_rollback_on_execute_failure(self, client, mock_db):
        """
        Inject side_effect=Exception into db.execute().
        Assert that db.rollback() is called and HTTP 500 is raised.
        """
        mock_db.execute.side_effect = Exception("Unique violation or disk full")

        payload = [
            {
                "commodity": "Natural Gas",
                "source": "Henry Hub",
                "date": "2026-09-01",
                "price": 2.45,
                "unit": "usd/mmbtu",
            }
        ]

        response = client.post("/records/", json=payload)

        assert response.status_code == 500
        assert "rolled back" in response.json()["detail"].lower()
        mock_db.execute.assert_called_once()
        mock_db.rollback.assert_called_once()
        mock_db.commit.assert_not_called()


# ============================================================================
# 2. Data Retrieval Endpoint Tests (GET /records/{commodity})
# ============================================================================

class TestDataRetrieval:
    def test_get_commodity_records_success(self, client, mock_db):
        """
        Test successful retrieval of records for an existing commodity.
        Assert 200 OK and properly serialized records.
        """
        # 1. Commodity exists check: db.scalar returns non-None ID
        mock_db.scalar.return_value = 1

        # 2. Mock records returned by db.scalars(...).all()
        fake_records = [
            PriceRecord(
                id=1,
                commodity="copper",
                source="source-a",
                date=date(2026, 8, 1),
                price=100.0,
                unit="usd/ton",
            ),
            PriceRecord(
                id=2,
                commodity="copper",
                source="source-b",
                date=date(2026, 8, 15),
                price=110.0,
                unit="usd/ton",
            ),
        ]
        mock_db.scalars.return_value.all.return_value = fake_records

        response = client.get("/records/copper")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2
        assert data[0]["id"] == 1
        assert data[0]["commodity"] == "copper"
        assert data[0]["price"] == 100.0
        assert data[1]["id"] == 2
        assert data[1]["price"] == 110.0

    def test_get_commodity_records_with_filters(self, client, mock_db):
        """
        Test retrieval with query parameters (source, date range).
        """
        mock_db.scalar.return_value = 1
        fake_records = [
            PriceRecord(
                id=1,
                commodity="copper",
                source="source-a",
                date=date(2026, 8, 1),
                price=100.0,
                unit="usd/ton",
            )
        ]
        mock_db.scalars.return_value.all.return_value = fake_records

        response = client.get("/records/copper?source=source-a&start_date=2026-08-01&end_date=2026-08-31")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["source"] == "source-a"

    def test_get_commodity_records_not_found(self, client, mock_db):
        """
        Assert 404 HTTP exception when the commodity does not exist in the database.
        """
        # Commodity existence check returns None
        mock_db.scalar.return_value = None

        response = client.get("/records/nonexistent_commodity")

        assert response.status_code == 404
        data = response.json()
        assert "not found" in data["detail"].lower()
        assert "nonexistent_commodity" in data["detail"].lower()

    def test_get_commodity_records_empty_when_filters_yield_no_data(self, client, mock_db):
        """
        When the commodity exists but filters result in 0 records, return [] with 200 OK.
        """
        mock_db.scalar.return_value = 1
        mock_db.scalars.return_value.all.return_value = []

        response = client.get("/records/copper?start_date=2025-01-01&end_date=2025-01-31")

        assert response.status_code == 200
        assert response.json() == []

    def test_get_commodity_records_invalid_date_range(self, client, mock_db):
        """
        Assert 400 Bad Request when start_date > end_date.
        """
        response = client.get("/records/copper?start_date=2026-09-01&end_date=2026-08-01")

        assert response.status_code == 400
        assert "start_date cannot be greater than end_date" in response.json()["detail"]


# ============================================================================
# 3. Analytics Endpoint Tests (GET /records/{commodity}/average)
# ============================================================================

class TestCommodityAnalytics:
    def test_get_commodity_average_price_success(self, client, mock_db):
        """
        Test successful calculation of commodity average price.
        Assert 200 OK with correct average_price, count, and currency_or_unit.
        """
        # 1. Commodity exists
        mock_db.scalar.return_value = 1

        # 2. Mock native aggregation result (average_price, count)
        agg_result = MagicMock()
        agg_result.average_price = 115.456
        agg_result.count = 4
        mock_db.execute.return_value.one.return_value = agg_result

        # 3. Mock distinct units lookup
        mock_db.scalars.return_value.all.return_value = ["usd/ton"]

        response = client.get("/records/copper/average")

        assert response.status_code == 200
        data = response.json()
        assert data["commodity"] == "copper"
        assert data["average_price"] == 115.46  # rounded to 2 decimal places
        assert data["count"] == 4
        assert data["currency_or_unit"] == "usd/ton"

    def test_get_commodity_average_price_with_explicit_unit_filter(self, client, mock_db):
        """
        Test average price when user specifies unit filter.
        """
        mock_db.scalar.return_value = 1

        agg_result = MagicMock()
        agg_result.average_price = 2000.0
        agg_result.count = 2
        mock_db.execute.return_value.one.return_value = agg_result

        response = client.get("/records/gold/average?unit=usd/oz")

        assert response.status_code == 200
        data = response.json()
        assert data["commodity"] == "gold"
        assert data["average_price"] == 2000.0
        assert data["count"] == 2
        assert data["currency_or_unit"] == "usd/oz"

    def test_get_commodity_average_price_commodity_not_found(self, client, mock_db):
        """
        Assert 404 HTTP exception when commodity does not exist at all.
        """
        mock_db.scalar.return_value = None

        response = client.get("/records/unknown_metal/average")

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()
        assert "unknown_metal" in response.json()["detail"].lower()

    def test_get_commodity_average_price_no_matching_records_for_filter(self, client, mock_db):
        """
        Assert 404 HTTP exception when commodity exists but no records match the filters
        (e.g., average_price is None or count == 0).
        """
        # Commodity exists
        mock_db.scalar.return_value = 1

        # Aggregation returns None / count 0
        agg_result = MagicMock()
        agg_result.average_price = None
        agg_result.count = 0
        mock_db.execute.return_value.one.return_value = agg_result

        response = client.get("/records/copper/average?start_date=2020-01-01&end_date=2020-01-31")

        assert response.status_code == 404
        assert "no matching records found" in response.json()["detail"].lower()

    def test_get_commodity_average_price_invalid_date_range(self, client, mock_db):
        """
        Assert 400 Bad Request when start_date > end_date.
        """
        response = client.get("/records/copper/average?start_date=2026-09-01&end_date=2026-08-01")

        assert response.status_code == 400
        assert "start_date cannot be greater than end_date" in response.json()["detail"]
