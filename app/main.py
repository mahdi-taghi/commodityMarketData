from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.db import Base, engine
from app.api import router as records_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize DB tables on startup for simplicity in skeleton phase
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="Commodity Market Data Processing Service",
    description="Service for ingesting, querying, and aggregating commodity price records.",
    version="0.1.0",
    lifespan=lifespan,
)

# Register routers
app.include_router(records_router)


@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "ok"}
