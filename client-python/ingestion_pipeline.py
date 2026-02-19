# Filename: dokument_ingest_pipeline.py
# Purpose: GUI app for selecting multiple documents and triggering an n8n
#          webhook (including file upload as multipart/form-data).
# Last modified: 02/17/2026
#-------------------------- Import: Libraries ----------------------------------
import os
import threading
import mimetypes
import uuid
import time
from urllib.parse import urlparse, urlunparse
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple
import customtkinter as ctk
import requests
import psycopg2
from tkinter import filedialog, messagebox
from tkinterdnd2 import TkinterDnD, DND_FILES 
from app_config.env_settings import EnvSettings
settings: EnvSettings = EnvSettings()
#-------------------------- Configuration: PostgreSQL --------------------------
# Purpose:
# Connection to the Postgres DB to load collections and determine doc_id/job_id
# based on the selected collection.
pg_host: str = settings.pg_host
pg_port: int = settings.pg_port
pg_db: str = settings.pg_db
pg_user: str = settings.pg_user
pg_password: str = settings.pg_password
# Purpose:
# Default tables/columns
# "collection" is the display name shown in the GUI.
# "doc_id" is the job ID that should be passed to n8n.
pg_table: str = settings.pg_table
pg_col_collection: str = settings.pg_col_collection
pg_col_doc_id: str = settings.pg_col_doc_id
pg_col_job_id: str = settings.pg_col_job_id
#-------------------------- Logic: PostgreSQL Repository -----------------------
# Purpose:
# Encapsulates all DB access (loading collections, determining doc_id).
class PostgresRepository:
    '''
    Database access layer for collections and doc_id/job_id.
    '''
    # Purpose:
    # Stores DB parameters.
    def __init__(self, pg_host: str, pg_port: int, pg_db: str, pg_user: str, 
                pg_password: str) -> None:
        '''
        Initializes the repository with connection details.
        '''
        self._host = pg_host
        self._port = pg_port
        self._db = pg_db
        self._user = pg_user
        self._password = pg_password
    # Purpose:
    # Establishes a psycopg2 connection.
    # Any error is re-raised as a RuntimeError (the GUI shows the message).
    def _connect(self) -> Any:
        '''
        Creates a new DB connection.
        '''
        if psycopg2 is None:
            raise RuntimeError(
                "psycopg2 ist nicht installiert. "
                "Bitte installieren: pip install psycopg2-binary"
            )
        return psycopg2.connect(
            host=self._host,
            port=self._port,
            dbname=self._db,
            user=self._user,
            password=self._password,
        )
    # Purpose:
    # Returns all collections (strings) for the GUI selection.
    def get_collections(self) -> Tuple[bool, List[str], str]:
        '''
        Loads the collections from the DB.

        Returns:
            (ok, collections, message)
        '''
        sql = (
            f"SELECT {pg_col_collection} "
            f"FROM {pg_table} "
            f"ORDER BY {pg_col_collection};"
        )
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql)
                    rows = cur.fetchall()
            collections = [str(r[0]) for r in rows if r and r[0] is not None]
            if not collections:
                return False, [], "Keine Collections in der DB gefunden."
            return True, collections, "OK"
        except Exception as exc:
            return False, [], f"DB-Fehler beim Laden der Collections: {exc}"
    # Purpose:
    # Determines doc_id/job_id for a selected collection.
    def get_doc_id_for_collection(self, collection: str) -> Tuple[bool, str, str]:
        '''
        Loads doc_id/job_id for a collection.
        
        Returns:
            (ok, doc_id, message)
        '''
        sql = (
            f"SELECT {pg_col_doc_id} "
            f"FROM {pg_table} "
            f"WHERE {pg_col_collection} = %s "
            f"LIMIT 1;"
        )
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, (collection,))
                    row = cur.fetchone()
            if not row or row[0] is None:
                return False, "", "Keine doc_id fuer diese Collection gefunden."
            return True, str(row[0]).strip(), "OK"
        except Exception as exc:
            return False, "", f"DB-Fehler beim Laden der doc_id: {exc}"
    def create_job_for_collection(self, collection: str) -> Tuple[bool, str, str]:
        '''
        Creates a new job for a collection and returns the new job_id.

        Purpose:
        - Postgres assigns job_id automatically (default/sequence).
        - doc_id is NOT NULL -> generated here as a UUID.

        Args:
            collection (str): Selected collection

        Returns:
            Tuple[bool, str, str]: (ok, job_id, message)
        '''
        # Purpose:
        # doc_id is NOT NULL in your table -> we generate a UUID.
        # job_id is assigned automatically by the DB (default) and is returned 
        # atomically via RETURNING.
        doc_id: str = str(uuid.uuid4())
        sql = (
            f"INSERT INTO {pg_table} (doc_id, {pg_col_collection}) "
            f"VALUES (%s, %s) "
            f"RETURNING job_id;"
        )
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, (doc_id, collection))
                    row = cur.fetchone()
            if not row or row[0] is None:
                return False, "", "Keine job_id von der DB erhalten."
            return True, str(row[0]).strip(), "OK"
        except Exception as exc:
            return False, "", f"DB-Fehler beim Anlegen des Jobs: {exc}"
    def get_next_job_id(self) -> Tuple[bool, str, str]:
        '''
        Fetches the next job_id from the DB sequence atomically, without creating
        a record.

        Purpose:
        - ingest_jobs has NOT NULL fields (e.g., s3_key). An INSERT without these
        fields is not possible.
        - We only need a unique job_id number for n8n.

        Returns:
            Tuple[bool, str, str]: (ok, job_id, message)
        '''
        # Purpose:
        # pg_get_serial_sequence determines the sequence for the 'job_id' column
        # of the table pg_table (can be schema-qualified).
        sql = "SELECT nextval(pg_get_serial_sequence(%s, %s));"
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, (pg_table, "job_id"))
                    row = cur.fetchone()
            if not row or row[0] is None:
                return False, "", "Keine job_id von der DB erhalten."
            return True, str(row[0]).strip(), "OK"
        except Exception as exc:
            return False, "", f"DB-Fehler beim Holen der job_id: {exc}"
#-------------------------- Configuration: n8n Webhook -------------------------
# Purpose:
# Central configuration for the webhook URL and bearer token.
# Primarily, the token is loaded from an environment variable (.env / OS).
webhook_url: str = settings.webhook_url
ingest_token: str = settings.ingest_token
# Purpose:
# Derives a suitable status URL from a webhook URL.
# Appends "/status" if it is not already present.
# Input:
# webhook: Base webhook URL (http/https).
# Output:
# str: Status URL or "" if the input is invalid.
# Edge cases:
# Empty strings / no http(s) -> "".
# Parse errors -> "".
def _build_status_url(webhook: str) -> str:
    '''
    Builds a status URL from a webhook URL.

    If the provided URL is valid (http/https), the path is extended so that it
    ends with "/status". If the input is invalid or parsing fails, an empty
    string is returned.

    Args:
        webhook (str): Base webhook URL.

    Returns:
        str: Status URL or "".
    '''
    webhook = (webhook or "").strip()
    if not webhook.startswith(("http://", "https://")):
        return ""
    try:
        p = urlparse(webhook)
        path = (p.path or "").rstrip("/")
        if path.endswith("/status"):
            status_path = path
        else:
            status_path = f"{path}/status"
        return urlunparse((p.scheme, p.netloc, status_path, "", "", ""))
    except Exception:
        return ""
status_url: str = getattr(settings, "status_url", "") or _build_status_url(webhook_url)
# Purpose:
# Base headers for requests using bearer auth.
# Content-Type is NOT set explicitly because for multipart/form-data requests
# requests sets the correct Content-Type including the boundary automatically.
# Notes:
# For JSON requests, JSON_HEADERS can be used.
HEADERS_BASE: dict = {"Authorization": f"Bearer {ingest_token}"}
# Purpose:
# JSON header variant (only use when you are actually sending JSON).
# Notes:
# Do NOT use with multipart/form-data, as it can break uploads.
JSON_HEADERS: dict = {"Authorization": f"Bearer {ingest_token}",
                        "Content-Type": "application/json"}
#-------------------------- Configuration: Allowed File Types ------------------
# Purpose:
# Central definition of the allowed extensions for the dialog and drag & drop.
# Notes:
# Validation is done by file extension (not by MIME/magic bytes).
ALLOWED_EXTENSIONS: Tuple[str, ...] = (".pdf", ".xlsx", ".docx")
#-------------------------- Data Model: Document -------------------------------
# Purpose:
# Encapsulates metadata for a selected document.
# Notes:
# Contains only path/name; no file contents are kept in memory.
@dataclass(frozen=True)
class Document:
    '''
    Represents a selected document on the local file system.
    '''
    path: str
    @property
    def name(self) -> str:
        '''
        Returns the file name (without the directory) for display.

        Returns:
            str: File name
        '''
        return os.path.basename(self.path)
#-------------------------- Logic: File Management -----------------------------
# Purpose:
# Manages a list of selected documents (add/remove/clear).
# Notes:
# No persistence; RAM only.
class DocumentStore:
    '''
    Stores and manages the currently selected documents.
    '''
    # Purpose:
    # Initializes the store with an empty document list.
    # Input/Output:
    # No parameters, no return value.
    def __init__(self) -> None:
        '''
        Creates an empty DocumentStore.
        '''
        self._documents: List[Document] = []
    # Purpose:
    # Adds new documents (from paths) without duplicates.
    # Input:
    # paths: List of file paths.
    # Output:
    # int: Number of newly added documents.
    def add_paths(self, paths: List[str]) -> int:
        '''
        Adds paths as documents (duplicates are ignored).

        Args:
            paths (List[str]): File paths

        Returns:
            int: Number of newly added documents
        '''
        existing = {doc.path for doc in self._documents}
        added = 0
        for path in paths:
            if path and path not in existing:
                self._documents.append(Document(path=path))
                existing.add(path)
                added += 1
        return added
    # Purpose:
    # Removes a document by index (GUI selection).
    # Input:
    # index: Index in the list.
    # Output:
    # bool: True if removed, otherwise False.
    def remove_at(self, index: int) -> bool:
        '''
        Removes a document at the specified position.

        Args:
            index (int): List index

        Returns:
            bool: True on success, otherwise False
        '''
        if index < 0 or index >= len(self._documents):
            return False

        self._documents.pop(index)
        return True
    # Purpose:
    # Clears the list completely.
    # Input/Output:
    # No parameters, no return value.
    def clear(self) -> None:
        '''
        Removes all documents from the store.
        '''
        self._documents.clear()
    # Purpose:
    # Returns a copy of the list for safe further processing.
    # Input/Output:
    # No parameters.
    # List[Document]: Copy of the document list.
    def get_all(self) -> List[Document]:
        '''
        Returns all stored documents as a copy.

        Returns:
            List[Document]: Document list
        '''
        return list(self._documents)
#-------------------------- Logic: n8n Webhook Client --------------------------
# Purpose:
# Encapsulates the HTTP call to the n8n webhook as multipart/form-data so that
# n8n receives binary data.
# Notes:
# The field name MUST match the webhook field name (here: "file").
# For multiple files, only 1 file is sent per request (intentional).
class N8nWebhookClient:
    '''
    HTTP client for triggering an n8n webhook.
    '''
    def __init__(self, timeout_seconds: int = 60) -> None:
        '''
        Creates an n8n webhook client.

        Args:
            timeout_seconds (int): Timeout for HTTP requests
        '''
        self._timeout_seconds = timeout_seconds
    # Purpose:
    # Sends documents to the webhook as multipart/form-data, exactly according to
    # the schema: files={"file": (...)} and data={...}.
    # Input:
    # url: Webhook URL
    # documents: Document list
    # token: Optional bearer token
    # Output:
    # Tuple[bool, str]: Success + status/error message.
    def trigger(self, url: str, documents: List[Document], collection: str,
                doc_id: str, token: Optional[str] = None) -> Tuple[bool, dict]:
        '''
        Triggers the n8n webhook and uploads files.

        Returns:
            ok=True:
            {
                "accepted": True,
                "results": [{"file","accepted","job_id","doc_id","status"}...],
                "errors": []
            }
            ok=False (mindestens ein Fehler):
            {
                "accepted": False,
                "results": [...],
                "errors": [{"file","status_code",
                            "error":{code,message,stage,hint,retryable}}...]
            }
        '''
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token.strip()}"
        results: List[dict] = []
        errors: List[dict] = []
        for doc in documents:
            # Purpose:
            # Open the file handle only within the request so it is safely closed 
            # and no attributes are missing on the Document.
            # The MIME type is derived from the file name.
            # Notes:
            # If the MIME type cannot be determined, application/octet-stream 
            # is used.
            if not os.path.isfile(doc.path):
                errors.append({
                    "file": doc.name,
                    "status_code": None,
                    "error": {"code": "FILE_NOT_FOUND",
                                "message": f"Datei nicht gefunden: {doc.path}",
                                "stage": "05_open_file"},
                })
                results.append({"file": doc.name, "accepted": False})
                continue
            data_payload = {"body[collection]": collection, "body[job_id]": doc_id}
            try:
                with open(doc.path, "rb") as f:
                    mime_type, _ = mimetypes.guess_type(doc.name)
                    if not mime_type:
                        mime_type = "application/octet-stream"
                    files = {"file": (doc.name, f, mime_type)}
                    response = requests.post(
                    url,
                    headers=headers,
                    files=files,
                    data=data_payload,
                    timeout=self._timeout_seconds,
                )
                payload = None
                try:
                    payload = response.json()
                except Exception:
                    payload = None
                if not (200 <= response.status_code < 300):
                    if isinstance(payload, dict) and payload.get("error"):
                        errors.append({
                            "file": doc.name,
                            "status_code": response.status_code,
                            "error": payload.get("error"),
                        })
                    else:
                        text_preview = (response.text or "").strip()[:500]
                        errors.append({
                            "file": doc.name,
                            "status_code": response.status_code,
                            "error": {"code": "HTTP_ERROR", "message": text_preview, 
                                        "stage": "10_start_webhook"},
                        })
                    results.append({"file": doc.name, "accepted": False})
                    continue
                if not isinstance(payload, dict):
                    errors.append({
                        "file": doc.name,
                        "status_code": response.status_code,
                        "error": {"code": "NO_JSON", 
                                "message": "Webhook antwortete nicht mit JSON.", 
                                "stage": "10_start_webhook"},
                    })
                    results.append({"file": doc.name, "accepted": False})
                    continue
                if payload.get("accepted") is False:
                    errors.append({
                        "file": doc.name,
                        "status_code": response.status_code,
                        "error": payload.get("error") or {"code": "REJECTED", 
                                                "message": "Request rejected"},
                    })
                    results.append({"file": doc.name, "accepted": False})
                    continue
                results.append({
                    "file": doc.name,
                    "accepted": True,
                    "job_id": payload.get("job_id"),
                    "doc_id": payload.get("doc_id") or doc_id,
                    "status": payload.get("status") or "queued",
                })
            except requests.RequestException as exc:
                errors.append({
                    "file": doc.name,
                    "status_code": None,
                    "error": {"code": "NETWORK_ERROR", "message": str(exc), 
                            "stage": "10_start_webhook", "retryable": True},
                })
                results.append({"file": doc.name, "accepted": False})
        ok = (len(errors) == 0)
        return ok, {"accepted": ok, "results": results, "errors": errors}
    def _on_collection_changed(self, value: str) -> None:
        '''
        Handler: Collection selection changed.
        '''
        collection = (value or "").strip()
        if not collection or collection == "(lade...)":
            self._doc_id_var.set("")
            return
        self._doc_id_var.set("")
        self._set_status(f"Collection '{collection}' geladen (doc_id gesetzt).")
    # Purpose:
    # Loads all collections from the DB and populates the combobox.
    def _load_collections_from_db(self) -> None:
        '''
        Loads collections from the DB into the GUI.
        '''
        ok, collections, msg = self._repo.get_collections()
        if not ok:
            self._set_status(msg)
            messagebox.showerror("DB", msg)
            self._collection_combo.configure(values=["(keine)"])
            self._collection_var.set("(keine)")
            return
        self._collection_combo.configure(values=collections)
        self._collection_var.set(collections[0])
        # Purpose:
        # Set the doc_id for the first collection right away.
        self._on_collection_changed(collections[0])
#-------------------------- GUI: Main Application (CustomTkinter) --------------
# Purpose:
# Provides the Windows GUI:
# * Select documents (multiple)
# * Display the list and remove entries
# * Display the n8n webhook URL/token (fixed configuration)
# * Trigger button (asynchronous so the GUI does not hang)
# * Exit button (closes the app completely)
# * Drag & drop (allowed types only)
# Notes:
# Drag & drop is only active if "tkinterdnd2" is installed.
# File type validation is based on the file extension.
ROOT_CLASS = ctk.CTk
if TkinterDnD is not None:
    ROOT_CLASS = TkinterDnD.Tk  # type: ignore  
class DocumentUploaderApp(ROOT_CLASS):  # type: ignore
    '''
    CustomTkinter GUI app for document upload and triggering n8n.
    '''
    # Purpose:
    # Called when the user selects a collection in the GUI.
    # Loads the corresponding doc_id/job_id from the DB and displays it.
    def _on_collection_changed(self, value: str) -> None:
        '''
        Handler: Collection selection changed.
        '''
        collection = (value or "").strip()
        if not collection or collection == "(lade...)":
            self._doc_id_var.set("")
            return
        self._doc_id_var.set("")
        self._set_status(f"Collection '{collection}' geladen (doc_id gesetzt).")
    # Purpose:
    # Loads all collections from the DB and populates the combobox.
    def _load_collections_from_db(self) -> None:
        '''
        Loads collections from the DB into the GUI.
        '''
        ok, collections, msg = self._repo.get_collections()
        if not ok:
            self._set_status(msg)
            messagebox.showerror("DB", msg)
            self._collection_combo.configure(values=["(keine)"])
            self._collection_var.set("(keine)")
            return
        self._collection_combo.configure(values=collections)
        self._collection_var.set(collections[0])
        # Purpose:
        # Set the doc_id for the first collection right away.
        self._on_collection_changed(collections[0])    
    # Purpose:
    # Initializes the GUI, store, and client.
    # Input/Output:
    # No parameters, no return value.
    def __init__(self) -> None:
        '''
        Creates the GUI and initializes the components.
        '''
        super().__init__()
        self._repo = PostgresRepository(pg_host=pg_host, pg_port=pg_port,
                    pg_db=pg_db, pg_user=pg_user, pg_password=pg_password)
        self._collection_var = ctk.StringVar(value="")
        self._doc_id_var = ctk.StringVar(value="")
        #------------------------- App Configuration --------------------------
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        self.title("Dokument Uploader (n8n Trigger)")
        self.geometry("1100x720")  
        self.minsize(980, 650)  
        # Unified exit handler for button + window close
        #      -> the app exits completely.
        self.protocol("WM_DELETE_WINDOW", self._on_exit)  
        #------------------------- Core Components ----------------------------
        self._store = DocumentStore()
        self._client = N8nWebhookClient(timeout_seconds=60)
        #------------------------- GUI Variables ------------------------------
        self._webhook_url_var = ctk.StringVar(value=webhook_url)
        self._status_var = ctk.StringVar(value="Bereit.")
        #------------------------- Build Layout -------------------------------
        self._build_layout()
        # Only load the DB now (status + combobox are in place).
        self._load_collections_from_db()
        # Optional drag & drop for allowed file types               
        self._setup_drag_and_drop() 
    # Purpose:
    # Builds the entire layout (frames, inputs, buttons, list, status).
    # Input/Output:
    # No parameters, no return value.
    def _build_layout(self) -> None:
        '''
        Creates all GUI elements and packs them into the window.
        '''
        # Main grid: documents on the left, configuration on the right
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2)
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)
        #------------------------- Left Section --------------------------------
        left_frame = ctk.CTkFrame(self, corner_radius=16)
        left_frame.grid(row=0, column=0, padx=16, pady=16, sticky="nsew")
        left_frame.grid_columnconfigure(0, weight=1)
        left_frame.grid_rowconfigure(2, weight=1)
        lbl_docs = ctk.CTkLabel(left_frame, text="Dokumente", 
                                font=ctk.CTkFont(size=18, weight="bold"))
        lbl_docs.grid(row=0, column=0, padx=12, pady=(12, 6), sticky="w")
        btn_row = ctk.CTkFrame(left_frame, fg_color="transparent")
        btn_row.grid(row=1, column=0, padx=12, pady=6, sticky="ew")
        btn_row.grid_columnconfigure(0, weight=1)
        btn_row.grid_columnconfigure(1, weight=1)
        btn_row.grid_columnconfigure(2, weight=1)
        btn_add = ctk.CTkButton(btn_row, text="Dokumente auswählen", 
                                command=self._on_add_documents)
        btn_add.grid(row=0, column=0, padx=6, pady=6, sticky="ew")
        btn_remove = ctk.CTkButton(btn_row, text="Auswahl entfernen",
                                    command=self._on_remove_selected)
        btn_remove.grid(row=0, column=1, padx=6, pady=6, sticky="ew")
        btn_clear = ctk.CTkButton(btn_row, text="Liste leeren", 
                                    command=self._on_clear_all)
        btn_clear.grid(row=0, column=2, padx=6, pady=6, sticky="ew")
        self._docs_text = ctk.CTkTextbox(left_frame, wrap="none")
        self._docs_text.grid(row=2, column=0, padx=12, pady=(6, 12),    
                                sticky="nsew")
        self._docs_text.configure(state="disabled")
        hint = ctk.CTkLabel(left_frame, text=(
                            "Hinweis: Entfernen per Index (rechts). "
                            "Drag&Drop: Dateien hier hineinziehen."))
        hint.grid(row=3, column=0, padx=12, pady=(0, 12), sticky="w")
        #------------------------- Right Section ------------------------------
        right_frame = ctk.CTkFrame(self, corner_radius=16)
        right_frame.grid(row=0, column=1, padx=(0, 16), pady=16, sticky="nsew")
        right_frame.grid_columnconfigure(0, weight=1)
        lbl_cfg = ctk.CTkLabel(
            right_frame,
            text="n8n Konfiguration",
            font=ctk.CTkFont(size=18, weight="bold"),
        )
        lbl_cfg.grid(row=0, column=0, padx=12, pady=(12, 6), sticky="w")
        collection_label = ctk.CTkLabel(right_frame, text="Collection (aus DB)")
        collection_label.grid(row=3, column=0, padx=12, pady=(8, 0), sticky="w")
        self._collection_combo = ctk.CTkComboBox(right_frame, 
                                                variable=self._collection_var,
                                                values=["(lade...)"], 
                                                command=self._on_collection_changed)
        self._collection_combo.grid(row=4, column=0, padx=12, pady=(4, 10), 
                                    sticky="ew")
        doc_id_label = ctk.CTkLabel(right_frame, text="doc_id / Job-ID (aus DB)")
        doc_id_label.grid(row=5, column=0, padx=12, pady=(8, 0), sticky="w")
        doc_id_entry = ctk.CTkEntry(right_frame, textvariable=self._doc_id_var)
        doc_id_entry.grid(row=6, column=0, padx=12, pady=(4, 10), sticky="ew")
        doc_id_entry.configure(state="disabled")
        results_label = ctk.CTkLabel(right_frame, text="Ergebnisse (Status / Fehler)")
        # Index controls are placed above the results box.
        idx_label = ctk.CTkLabel(
            right_frame,
            text="Index für Entfernen (0..n-1)",
        )
        idx_label.grid(row=7, column=0, padx=12, pady=(8, 0), sticky="w")
        self._remove_index_var = ctk.StringVar(value="")
        idx_entry = ctk.CTkEntry(
            right_frame,
            textvariable=self._remove_index_var,
            placeholder_text="z. B. 0",
        )
        idx_entry.grid(row=8, column=0, padx=12, pady=(4, 10), sticky="ew")
        results_label.grid(row=9, column=0, padx=12, pady=(8, 0), sticky="w")
        # Purpose:
        # The results box should keep its current height.
        self._results_text = ctk.CTkTextbox(right_frame, wrap="word", height=180)
        self._results_text.grid(row=10, column=0, padx=12, pady=(4, 10), sticky="nsew")
        self._results_text.configure(state="disabled")
        # Only the result row is allowed to grow so the button stays visible.
        right_frame.grid_rowconfigure(10, weight=1)  
        self._trigger_button = ctk.CTkButton(
            right_frame,
            text="Dokument senden n8n",
            command=self._on_trigger_webhook,
        )
        self._trigger_button.grid(row=11, column=0, padx=12, pady=(6, 12), sticky="ew")
        self._progress = ctk.CTkProgressBar(right_frame)
        self._progress.grid(row=12, column=0, padx=12, pady=(0, 12), sticky="ew")
        self._progress.set(0.0)
        #------------------------- Status Bar at the Bottom --------------------
        status_frame = ctk.CTkFrame(self, corner_radius=0)
        status_frame.grid(row=1, column=0, columnspan=2, sticky="ew")
        status_frame.grid_columnconfigure(0, weight=1)
        status_frame.grid_columnconfigure(1, weight=0)  
        status_lbl = ctk.CTkLabel(status_frame, textvariable=self._status_var,
                            anchor="w")
        status_lbl.grid(row=0, column=0, padx=12, pady=8, sticky="ew")
        # Exit button closes the app completely                   
        btn_exit = ctk.CTkButton(status_frame, text="Beenden", command=self._on_exit,
                                    width=120)
        btn_exit.grid(row=0, column=1, padx=12, pady=8, sticky="e")
    # Purpose:
    # Updates the left document display based on the current store.
    # Shows an index per document (for "Remove selection") + file name + path.
    # Input/Output:
    # No parameters, no return value.
    def _refresh_documents_view(self) -> None:
        '''
        Updates the document list in the left text field.

        Display format:
            [0] file.pdf
                C:\path\to\file.pdf

        Returns:
            None
        '''
        # Purpose:
        # Fetch the current documents from the store (copy).
        docs: List[Document] = self._store.get_all()
        # Purpose:
        # The textbox is "disabled" -> briefly enable it for writing.
        self._docs_text.configure(state="normal")
        # Purpose:
        # Clear the previous content completely.
        self._docs_text.delete("1.0", "end")
        # Purpose:
        # Rebuild the contents.
        if not docs:
            self._docs_text.insert("end", "(keine Dokumente ausgewählt)\n")
        else:
            for idx, doc in enumerate(docs):
                self._docs_text.insert("end", f"[{idx}] {doc.name}\n")
                self._docs_text.insert("end", f"    {doc.path}\n\n")
        # Purpose:
        # Lock it again so the user cannot edit the field manually.
        self._docs_text.configure(state="disabled")
    # Purpose:
    # Handler: the app should close completely (button + window X).
    # Input/Output:
    # No parameters, no return value.
    def _on_exit(self) -> None:
        '''
        Closes the application completely.
        '''
        # Purpose:
        # Cleanly shuts down the Tk event loop and destroys the window.
        # "quit()" exits mainloop, "destroy()" removes the widgets.
        try:
            self.quit()
        finally:
            self.destroy()
    # Purpose:
    # Initializes drag & drop (if tkinterdnd2 is available) for the text field.
    # Input/Output:
    # No parameters, no return value.
    def _setup_drag_and_drop(self) -> None:
        '''
        Enables drag & drop for allowed files.
        '''
        # Purpose:
        # If TkinterDnD is not available, we only print a notice.
        if TkinterDnD is None or DND_FILES is None:
            self._set_status(
                "Hinweis: Drag&Drop deaktiviert (tkinterdnd2 nicht installiert)."
            )
            return
        # Purpose:
        # Drop registration requires the DnD methods on the root.
        if not hasattr(self, "drop_target_register") or not hasattr(self, "dnd_bind"):
            self._set_status(
                "Hinweis: Drag&Drop nicht verfügbar (DnD-Hooks fehlen# Zweck:"
            )
            return
        # Purpose:
        # CTkTextbox wraps a real Text widget internally.
        # We first try to use the internal widget.
        target_widget = getattr(self._docs_text, "_textbox", self._docs_text)
        try:
            target_widget.drop_target_register(DND_FILES)
            target_widget.dnd_bind("<<Drop>>", self._on_drop_files)
            self._set_status("Bereit. (Drag&Drop aktiv)")
        except Exception:
            self._set_status("Hinweis: Drag&Drop konnte nicht aktiviert werden.")
    # Purpose:
    # Handler: files are dropped via drag & drop -> validate
    #   -> accept allowed types only.
    # Input/Output:
    # event: TkDnD event
    # No return value.
    def _on_drop_files(self, event: object) -> None:
        '''
        Adds files dropped via drag & drop to the list.
        '''
        # Purpose:
        # tkinterdnd2 often returns paths as a Tcl list (with {} around paths that
        # contain spaces).
        data = getattr(event, "data", "")
        if not data:
            self._set_status("Drag&Drop: Keine Daten empfangen.")
            return
        try:
            raw_paths = list(self.tk.splitlist(data))
        except Exception:
            raw_paths = [str(data)]
        cleaned_paths: List[str] = []
        for p in raw_paths:
            path = (p or "").strip()
            if path.startswith("{") and path.endswith("}"):
                path = path[1:-1].strip()
            if path:
                cleaned_paths.append(path)
        allowed_paths: List[str] = []
        rejected: List[str] = []
        for path in cleaned_paths:
            # Purpose:
            # Accept only real files (no directories).
            if not os.path.isfile(path):
                rejected.append(path)
                continue
            # Purpose:
            # Validate the file extension (allowed types only).
            _, ext = os.path.splitext(path)
            if ext.lower() not in ALLOWED_EXTENSIONS:
                rejected.append(path)
                continue
            allowed_paths.append(path)
        if not allowed_paths:
            messagebox.showerror(
                "Drag&Drop",
                "Keine erlaubten Dateien erkannt.\n"
                "Erlaubt: .pdf, .xlsx, .docx",
            )
            self._set_status("Drag&Drop: Keine erlaubten Dateien.")
            return
        added = self._store.add_paths(allowed_paths)
        self._refresh_documents_view()
        if rejected:
            messagebox.showwarning(
                "Drag&Drop",
                "Einige Dateien wurden abgewiesen (nicht erlaubt/kein File).",
            )
        self._set_status(f"Drag&Drop: {added} Datei(en) hinzugefuegt.")
    # Purpose:
    # Opens the file dialog and adds the selected files to the store.
    # Input/Output:
    # No parameters, no return value.
    def _on_add_documents(self) -> None:
        '''
        Handler: Select documents and add them to the list.
        '''
        paths = filedialog.askopenfilenames(
            title="Dokumente auswählen",
            filetypes=[
                ("Erlaubte Dokumente", "*.pdf *.xlsx *.docx"),
                ("PDF", "*.pdf"),
                ("Excel", "*.xlsx"),
                ("Word", "*.docx"),
            ],
        )
        if not paths:
            self._set_status("Keine Dateien ausgewählt.")
            return
        # Additional extension validation against ALLOWED_EXTENSIONS
        #      -> behavior is stable and consistent.           
        allowed_paths: List[str] = []
        rejected = 0
        for path in list(paths):
            _, ext = os.path.splitext(path)
            if ext.lower() in ALLOWED_EXTENSIONS:
                allowed_paths.append(path)
            else:
                rejected += 1
        if not allowed_paths:
            messagebox.showerror(
                "Fehler",
                "Keine erlaubten Dateien ausgewählt.\n"
                "Erlaubt: .pdf, .xlsx, .docx",
            )
            self._set_status("Keine erlaubten Dateien.")
            return
        added = self._store.add_paths(allowed_paths)
        self._refresh_documents_view()
        if rejected > 0:
            messagebox.showwarning(
                "Hinweis",
                "Einige Dateien wurden ignoriert (nicht erlaubt).",
            )
        self._set_status(f"{added} Datei(en) hinzugefügt.")
    # Purpose:
    # Removes a document from the input field by index.
    # Input/Output:
    # No parameters, no return value.
    def _on_remove_selected(self) -> None:
        '''
        Handler: Removes a document by the specified index.
        '''
        raw = (self._remove_index_var.get() or "").strip()
        if not raw:
            messagebox.showinfo(
                "Info",
                "Bitte einen Index zum Entfernen angeben (z. B. 0).",
            )
            return
        try:
            index = int(raw)
        except ValueError:
            messagebox.showerror("Fehler", "Index muss eine ganze Zahl sein.")
            return
        removed = self._store.remove_at(index)
        if not removed:
            messagebox.showerror(
                "Fehler",
                "Ungültiger Index. Bitte 0..n-1 verwenden.",
            )
            return
        self._refresh_documents_view()
        self._set_status(f"Dokument an Index {index} entfernt.")
    # Purpose:
    # Clears all documents in the store and updates the display.
    # Input/Output:
    # No parameters, no return value.
    def _on_clear_all(self) -> None:
        '''
        Handler: Clears the entire document list.
        '''
        self._store.clear()
        self._refresh_documents_view()
        self._set_status("Liste geleert.")
    # Purpose:
    # Starts the webhook request in a thread (the GUI stays responsive).
    # Input/Output:
    # No parameters, no return value.
    def _on_trigger_webhook(self) -> None:
        '''
        Handler: Triggers the n8n webhook asynchronously.
        '''
        url = webhook_url
        token = ingest_token
        status_api = status_url
        docs = self._store.get_all()
        self._trigger_button.configure(state="disabled")
        self._progress.set(0.2)
        self._set_status("Sende an n8n ...")
        thread = threading.Thread(target=self._trigger_worker, args=(url, token, 
                                docs, status_api), daemon=True)
        thread.start()
    # Purpose:
    # Background worker for the HTTP call; display the result via the UI thread.
    # Input:
    # url, token, docs
    # Output:
    # No return value.
    # Purpose:
    # Sets the status text in the status bar at the bottom.
    # Input:
    # msg: Status message
    # Output:
    # No return value.
    def _set_status(self, msg: str) -> None:
        '''
        Sets the status text in the GUI.

        Args:
            msg (str): Status message

        Returns:
            None
        '''
        self._status_var.set(msg)
    # Purpose:
    # Appends a line of text to the results text field.
    # Input:
    # line: Text line
    # Output:
    # No return value.
    def _results_append(self, line: str) -> None:
        '''
        Writes a line to the results field (not thread-safe).

        Args:
            line (str): Line of text to output.

        Returns:
            None
        '''
        self._results_text.configure(state="normal")
        self._results_text.insert("end", line.rstrip() + "\n")
        self._results_text.see("end")
        self._results_text.configure(state="disabled")
    # Purpose:
    # Schedules writing to the results text field on the UI thread.
    # Input:
    # line: Text line
    # Output:
    # No return value.
    def _ui_results_append(self, line: str) -> None:
        '''
        Writes to the results field in a thread-safe way.

        Args:
            line (str): Line of text to output.

        Returns:
            None
        '''
        self.after(0, lambda: self._results_append(line))
    # Purpose:
    # Updates the progress bar value in a thread-safe way.
    # Input:
    # value: Progress 0..1
    # Output:
    # No return value.
    def _ui_progress(self, value: float) -> None:
        '''
        Sets the progress value in a thread-safe way.

        Args:
            value (float): Progress 0..1

        Returns:
            None
        '''
        def _set() -> None:
            '''
            Sets the progress value on the UI thread.
            
            Returns:
                None
            '''
            self._progress.set(value)
        self.after(0, _set)
    # Purpose:
    # Background worker for the HTTP call; display the result via the UI thread.
    # Input:
    # url, token, docs, status_api
    # Output:
    # No return value.
    def _trigger_worker(
        self,
        url: str,
        token: Optional[str],
        docs: List[Document],
        status_api: str,
    ) -> None:
        '''
        Runs the webhook trigger in the background.

        - Uploads all files
        - Writes accepted/errors per file to the GUI
        - Starts status polling per job_id (if a status API is configured)

        Args:
            url (str): Webhook URL
            token (Optional[str]): Optional bearer token
            docs (List[Document]): Documents to upload
            status_api (str): Optional status API endpoint

        Returns:
            None
        '''
        try:
            self._ui_progress(0.4)
            collection = (self._collection_var.get() or "").strip()
            # Purpose:
            # Generate and display a client-side doc_id for tracking.
            client_doc_id = str(uuid.uuid4())
            self.after(0, self._doc_id_var.set, client_doc_id)
            ok, payload = self._client.trigger(
                url=url,
                documents=docs,
                collection=collection,
                doc_id=client_doc_id,
                token=token,
            )
            for r in payload.get("results", []):
                file_name = r.get("file") or ""
                if r.get("accepted"):
                    job_id = r.get("job_id")
                    self._ui_results_append(
                        f"[{file_name}] accepted → job_id={job_id}"
                    )
                    if status_api and job_id:
                        threading.Thread(
                            target=self._poll_job_until_done,
                            args=(status_api, token, job_id, file_name),
                            daemon=True,
                        ).start()
                else:
                    self._ui_results_append(
                        f"[{file_name}] Upload rejected/failed"
                    )
            for e in payload.get("errors", []):
                file_name = e.get("file") or ""
                err = e.get("error") or {}
                code = err.get("code", "ERROR")
                msg = err.get("message", "")
                self._ui_results_append(
                    f"[{file_name}] {code}: {msg}"
                )
            self._ui_progress(1.0)
            self.after(0, self._finish_trigger, ok, "Upload abgeschlossen")
        except Exception as exc:
            self._ui_results_append(f"Interner Fehler im Worker: {exc}")
            self.after(0, self._finish_trigger, False, "Interner Fehler")
    # Purpose:
    # Finishes the trigger process and re-enables the GUI.
    # Input/Output:
    # ok: True/False, msg: Status message
    def _finish_trigger(self, ok: bool, msg: str) -> None:
        '''
        Finishes the trigger process and re-enables the GUI.

        Args:
            ok (bool): Overall success (True if all uploads were successful)
            msg (str): Status message

        Returns:
            None
        '''
        self._trigger_button.configure(state="normal")
        self._progress.set(0.0)
        self._set_status(msg) 
        if ok:
            messagebox.showinfo("Erfolg", msg)
        else:
            messagebox.showerror("Fehler", msg)
    # Purpose:
    # Polls the status API until "done" or "error" or a timeout occurs.
    # Input:
    # status_api, token, job_id, file_name
    # Output:
    # No return value.
    def _poll_job_until_done(
        self,
        status_api: str,
        token: Optional[str],
        job_id: str,
        file_name: str,
    ) -> None:
        '''
        Polls the status API until the job is completed.

        Args:
            status_api (str): Status endpoint
            token (Optional[str]): Bearer token
            job_id (str): Upload job ID
            file_name (str): Display name of the file

        Returns:
            None
        '''
        headers: dict = {}
        if token:
            headers["Authorization"] = f"Bearer {token.strip()}"
        poll_interval_s = 0.75
        deadline = time.time() + 180
        last_status = None
        while time.time() < deadline:
            try:
                resp = requests.get(
                    status_api,
                    headers=headers,
                    params={"job_id": job_id},
                    timeout=15,
                )
                payload = None
                try:
                    payload = resp.json()
                except Exception:
                    payload = None
                if not (200 <= resp.status_code < 300):
                    preview = (resp.text or "").strip()[:200]
                    self._ui_results_append(
                        f"[{file_name}] Status-API HTTP "
                        f"{resp.status_code}: {preview}"
                    )
                    time.sleep(poll_interval_s)
                    continue
                if not isinstance(payload, dict):
                    self._ui_results_append(
                        f"[{file_name}] Status-API: Kein JSON."
                    )
                    time.sleep(poll_interval_s)
                    continue
                status = payload.get("status")
                if status and status != last_status:
                    last_status = status
                    self._ui_results_append(f"[{file_name}] STATUS={status}")
                if status in ("done", "error"):
                    if status == "done":
                        self._ui_results_append(f"[{file_name}] DONE")
                    else:
                        err = payload.get("error") or {}
                        code = err.get("code", "UNKNOWN")
                        msg = err.get("message", "Unbekannter Fehler")
                        self._ui_results_append(
                            f"[{file_name}] {code}: {msg}"
                        )
                    return
            except requests.RequestException as exc:
                self._ui_results_append(
                    f"[{file_name}] Status-API Netzwerkfehler: {exc}"
                )
            time.sleep(poll_interval_s)
        self._ui_results_append(
            f"[{file_name}] ⏱ Timeout: Job nicht abgeschlossen "
            f"(job_id={job_id})"
        )
#-------------------------- Entry Point ----------------------------------------
# Purpose:
# Starts the app as a Windows desktop application.
def main() -> None:
    '''
    Application entry point.
    '''
    app = DocumentUploaderApp()
    app.mainloop()

if __name__ == "__main__":
    main()