"""ตั้งค่าระบบจากตัวแปรแวดล้อม (ดู .env.example) — ไม่มีค่าใดเรียกบริการที่คิดเงิน

EXTRACTOR     auto (ค่าเริ่มต้น: ลอง Ollama ก่อน ถ้าไม่มีใช้ Tesseract) | ollama | tesseract | tesseract_basic | mock
OLLAMA_MODEL  qwen3.5:4b
OLLAMA_URL    http://127.0.0.1:11434
DB_PATH       data/app.db
FILES_DIR     data/files
DEMO_MODE     1 = สร้างผู้ใช้ตัวอย่างครั้งแรก
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path) -> None:
    """อ่านไฟล์ .env แบบง่าย (KEY=VALUE) ถ้ามี โดยไม่ทับตัวแปรที่ตั้งไว้แล้ว"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_dotenv(ROOT / ".env")

EXTRACTOR = os.environ.get("EXTRACTOR", "auto").lower()
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:4b")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
DB_PATH = Path(os.environ.get("DB_PATH", ROOT / "data" / "app.db"))
DB_PATH = DB_PATH if DB_PATH.is_absolute() else ROOT / DB_PATH
FILES_DIR = Path(os.environ.get("FILES_DIR", ROOT / "data" / "files"))
FILES_DIR = FILES_DIR if FILES_DIR.is_absolute() else ROOT / FILES_DIR
DEMO_MODE = os.environ.get("DEMO_MODE", "1") == "1"
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "demo1234")
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "10"))

# ข้อมูลบริษัทเริ่มต้น (บริษัทสมมติตามโจทย์) — แก้ได้ในหน้า "ตั้งค่าบริษัท"
DEFAULT_COMPANY = {
    "name": "บริษัท เอกสารอัจฉริยะ (ตัวอย่าง) จำกัด",
    "tax_id": "0105560000018",
    "address": "99/9 ถนนตัวอย่าง แขวงสุริยวงศ์ เขตบางรัก กรุงเทพมหานคร 10500",
    "province": "กรุงเทพมหานคร",
}
