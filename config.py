import os
from pathlib import Path


PROJECT_PATH = Path(__file__).resolve().parent
DATA_PATH = Path(os.getenv("OPTIPARKING_DATA_DIR", str(PROJECT_PATH / "data")))
DATA_PATH.mkdir(parents=True, exist_ok=True)

# Recognition service configuration.
TESSERACT_PATH = os.getenv("TESSERACT_PATH", r"C:\Program Files\Tesseract-OCR\tesseract.exe")
MODEL_PATH = os.getenv("MODEL_PATH", "besten.pt")

# Functional local MVP: SQLite requires no external database installation.
# The repository can later point this persistence layer to PostgreSQL.
DATABASE_PATH = os.getenv("OPTIPARKING_DB_PATH", str(DATA_PATH / "optiparking.db"))
YAPE_QR_PATH = os.getenv(
    "OPTIPARKING_YAPE_QR_PATH", str(PROJECT_PATH / "assets" / "yape_qr.jpeg")
)
REPORTS_PATH = os.getenv("OPTIPARKING_REPORT_DIR", str(PROJECT_PATH / "reportes"))
# Tokens stay local in the desktop edition. Used when migrating older databases.
TICKET_PREFIX = os.getenv("OPTIPARKING_TICKET_PREFIX", "OPTIPARKING://ticket").rstrip("/")

TARIFA_POR_HORA_DEFECTO = float(os.getenv("OPTIPARKING_TARIFA_HORA", "5.00"))
MONEDA = "S/"
NOMBRE_PLAYA = os.getenv("OPTIPARKING_NOMBRE_PLAYA", "OptiParking Arequipa")
CAPACIDAD_TOTAL = int(os.getenv("OPTIPARKING_CAPACIDAD", "40"))

# Desktop operator color palette.
COLOR_PRIMARIO = "#1f538d"
COLOR_EXITO = "#2ecc71"
COLOR_ADVERTENCIA = "#e67e22"
COLOR_FONDO_CARD = "#2b2b2b"
