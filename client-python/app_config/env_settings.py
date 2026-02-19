# File name: settings.py
# Purpose: Central management of all environment variables
# Last change: 17.02.2026

import os
from dotenv import load_dotenv

# Loads environment variables from the .env file
load_dotenv()

#-------------------- Configuration: Environment Variables ---------------------
# Purpose:
# - Provides a single place to read environment variables.
# - Handles type conversion (e.g., int, bool).
# - Validates required values.
class EnvSettings:
    '''
    Central access class for environment variables.

    Responsibilities:
    - Read all required environment variables
    - Type conversion (e.g., int, bool)
    - Validation of mandatory values
    '''

    def __init__(self) -> None:
        #------------------------ PostgreSQL Connection ------------------------
        self.pg_host: str = os.getenv("PG_HOST", "localhost")
        self.pg_port: int = self._get_int("PG_PORT", 5432)
        self.pg_db: str = os.getenv("PG_DB", "postgres")
        self.pg_user: str = os.getenv("PG_USER", "postgres")
        self.pg_password: str = os.getenv("PG_PASSWORD", "")
        self.pg_table: str = os.getenv("PG_TABLE", "collections")

        #------------------------ PostgreSQL Columns --------------------------
        self.pg_col_collection: str = os.getenv(
            "PG_COL_COLLECTION",
            "collection"
        )
        self.pg_col_doc_id: str = os.getenv("PG_COL_DOC_ID", "doc_id")
        self.pg_col_job_id: str = os.getenv("PG_COL_JOB_ID", "job_id")

        #-------------------------- External Services -------------------------
        self.webhook_url: str = self._get_required("WEBHOOK_URL")
        self.ingest_token: str = self._get_required("INGEST_TOKEN")

        #--------------------------- General Flags ----------------------------
        self.debug: bool = self._get_bool("DEBUG")

    #-------------------------------------------------------------------------
    # Helper methods
    #-------------------------------------------------------------------------
    def _get_required(self, name: str) -> str:
        '''
        Reads a required environment variable.

        Raises:
            RuntimeError: If the variable is missing or empty.
        '''
        value: str | None = os.getenv(name)

        if value is None or value == "":
            raise RuntimeError(
                f"Environment variable {name} is missing"
            )
        return value

    def _get_bool(self, name: str) -> bool:
        '''
        Reads a boolean environment variable.

        Expected values:
        - "true"  -> True
        - anything else -> False
        '''
        value: str | None = os.getenv(name)
        return value == "true"

    def _get_int(self, name: str, default: int) -> int:
        '''
        Reads an integer environment variable.

        Raises:
            RuntimeError: If the value is not a valid integer.
        '''
        value: str = os.getenv(name, str(default))
        try:
            return int(value)
        except ValueError as exc:
            raise RuntimeError(
                f"Environment variable {name} is not an integer"
            ) from exc
