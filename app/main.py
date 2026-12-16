import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from strawberry.fastapi import GraphQLRouter

from app import models  # noqa: F401  (registra las tablas)
from app.database import Base, SessionLocal, engine
from app.schema import schema
from app.seed import seed_if_empty

log = logging.getLogger("cierre")
DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard"


def wait_for_database(retries: int = 60, delay: float = 2.0) -> None:
    for attempt in range(1, retries + 1):
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("MySQL no disponible (%s/%s): %s", attempt, retries, exc)
            time.sleep(delay)
    raise RuntimeError("No fue posible conectar con MySQL")


@asynccontextmanager
async def lifespan(_: FastAPI):
    wait_for_database()
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        if seed_if_empty(db):
            log.warning("Semilla cargada")
    yield


app = FastAPI(title="Cierre Financiero", lifespan=lifespan)

graphql_app = GraphQLRouter(schema, graphql_ide="graphiql")
app.include_router(graphql_app, prefix="/graphql")

app.mount("/static", StaticFiles(directory=DASHBOARD_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(DASHBOARD_DIR / "index.html")
