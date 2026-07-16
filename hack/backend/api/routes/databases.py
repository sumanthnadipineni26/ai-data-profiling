"""Database inspection endpoints."""
from fastapi import APIRouter

import config as legacy_config
from backend.models.profiling import ConnectionInfo, DatabaseListResponse, DatabaseSchemaResponse
from src import db_schema_loader


router = APIRouter(prefix="/databases", tags=["Databases"])


@router.post("/list", response_model=DatabaseListResponse)
def list_databases(connection: ConnectionInfo) -> dict:
    databases = db_schema_loader.list_databases(
        connection.server or legacy_config.SQL_SERVER,
        connection.user,
        connection.password,
        connection.driver or legacy_config.SQL_DRIVER,
        connection.trusted_connection,
    )
    return {"server": connection.server or legacy_config.SQL_SERVER, "databases": databases}


@router.post("/schema", response_model=DatabaseSchemaResponse)
def load_database_schema(connection: ConnectionInfo) -> dict:
    schema = db_schema_loader.load_schema_from_db(
        connection.server or legacy_config.SQL_SERVER,
        connection.database or legacy_config.SQL_DATABASE,
        connection.user,
        connection.password,
        connection.driver or legacy_config.SQL_DRIVER,
        connection.trusted_connection,
    )
    return {
        "server": connection.server or legacy_config.SQL_SERVER,
        "database": connection.database or legacy_config.SQL_DATABASE,
        "schema_data": schema,
    }
