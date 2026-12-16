"""
Document library: valuations, reports, decks, models, research, etc.

Files are addressed by a key "<Section>/<file name>" inside a per-user Library. A Library
sits on top of a storage backend:

* LocalStore - a folder on this machine. Fine for running locally; on most hosting
  platforms the disk is wiped on restart, so don't rely on it for a live site.
* S3Store    - any S3-compatible bucket (AWS S3, Cloudflare R2, Backblaze B2, Supabase
  Storage, MinIO). Configure it under [storage] in .streamlit/secrets.toml.

Sections are configured in config.FILE_SECTIONS.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from datetime import datetime
from pathlib import Path, PurePosixPath

import pandas as pd

import config

PROJECT_DIR = Path(__file__).resolve().parent.parent
ROOT = PROJECT_DIR / "files"          # single-user (no sign-in) library, as before
USERS_ROOT = PROJECT_DIR / "user_files"  # per-user libraries when stored locally
SECTIONS: list[str] = list(config.FILE_SECTIONS)
QUOTA_BYTES = int(config.FILE_QUOTA_MB * 1024 * 1024)

KINDS = {
    "pdf": "PDF", "xlsx": "Excel", "xlsm": "Excel", "xls": "Excel", "csv": "CSV",
    "pptx": "PowerPoint", "ppt": "PowerPoint", "key": "Keynote",
    "docx": "Word", "doc": "Word", "txt": "Text", "md": "Markdown",
    "png": "Image", "jpg": "Image", "jpeg": "Image", "gif": "Image", "webp": "Image",
    "json": "JSON", "py": "Python", "ipynb": "Notebook", "zip": "Archive",
}
COLUMNS = ["Name", "Section", "Type", "Size", "Modified", "Bytes", "Key"]


class QuotaExceeded(Exception):
    pass


@dataclass
class Entry:
    key: str          # "<Section>/<name>"
    size: int
    modified: datetime


# ---------------------------------------------------------------------------
# Storage backends. Keys are POSIX-style relative paths; backends never see
# anything outside their own root/prefix.
# ---------------------------------------------------------------------------
class LocalStore:
    kind = "This computer"

    def __init__(self, root: Path):
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise ValueError("Key is outside the library")
        return p

    def list(self) -> list[Entry]:
        if not self.root.exists():
            return []
        out = []
        for p in self.root.rglob("*"):
            if p.is_file() and not p.name.startswith("."):
                s = p.stat()
                out.append(Entry(p.relative_to(self.root).as_posix(), s.st_size,
                                 datetime.fromtimestamp(s.st_mtime)))
        return out

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def write(self, key: str, data: bytes) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def move(self, src: str, dst: str) -> None:
        d = self._path(dst)
        d.parent.mkdir(parents=True, exist_ok=True)
        self._path(src).rename(d)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    @property
    def location(self) -> str:
        return str(self.root)


class S3Store:
    kind = "Cloud storage"

    def __init__(self, bucket: str, prefix: str, client):
        self.bucket, self.prefix, self.s3 = bucket, prefix.rstrip("/") + "/", client

    def _k(self, key: str) -> str:
        key = PurePosixPath(key).as_posix()
        if key.startswith("/") or ".." in PurePosixPath(key).parts:
            raise ValueError("Key is outside the library")
        return self.prefix + key

    def list(self) -> list[Entry]:
        out = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=self.prefix):
            for obj in page.get("Contents", []):
                key = obj["Key"][len(self.prefix):]
                if key and not key.endswith("/"):
                    out.append(Entry(key, obj["Size"],
                                     obj["LastModified"].astimezone().replace(tzinfo=None)))
        return out

    def exists(self, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=self.bucket, Key=self._k(key))
            return True
        except Exception:
            return False

    def read(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=self._k(key))["Body"].read()

    def write(self, key: str, data: bytes) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=self._k(key), Body=data)

    def move(self, src: str, dst: str) -> None:
        self.s3.copy_object(Bucket=self.bucket, Key=self._k(dst),
                            CopySource={"Bucket": self.bucket, "Key": self._k(src)})
        self.delete(src)

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=self._k(key))

    @property
    def location(self) -> str:
        return f"s3://{self.bucket}/{self.prefix}"


def user_id(issuer: str, subject: str) -> str:
    """Stable, filesystem-safe ID for a signed-in user (never their email)."""
    return hashlib.sha256(f"{issuer}|{subject}".encode()).hexdigest()[:24]


def make_store(storage_cfg, uid: str | None):
    """Backend for one user (uid=None -> the single-user local library)."""
    cfg = dict(storage_cfg or {})
    if cfg.get("backend") == "s3":
        client = _s3_client(cfg.get("endpoint_url") or None, cfg.get("region") or None,
                            cfg.get("access_key_id"), cfg.get("secret_access_key"))
        prefix = f"{cfg.get('prefix', 'quant-terminal')}/{uid or 'local'}"
        return S3Store(cfg["bucket"], prefix, client)
    return LocalStore(USERS_ROOT / uid if uid else ROOT)


@lru_cache(maxsize=4)
def _s3_client(endpoint_url, region, key_id, secret):
    """One S3 client per configuration (clients are thread-safe and costly to create)."""
    import boto3  # optional dependency, only needed for cloud storage
    return boto3.client("s3", endpoint_url=endpoint_url, region_name=region,
                        aws_access_key_id=key_id, aws_secret_access_key=secret)


# ---------------------------------------------------------------------------
# Library: section-aware file operations on top of a store
# ---------------------------------------------------------------------------
def safe_name(name: str) -> str:
    """Strip any path parts and characters that aren't safe in a filename."""
    name = PurePosixPath(name.replace("\\", "/")).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "file"


def kind(name: str) -> str:
    ext = PurePosixPath(name).suffix.lower().lstrip(".")
    return KINDS.get(ext, ext.upper() or "File")


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:,.0f} {unit}" if unit == "B" else f"{size:,.1f} {unit}"
        size /= 1024
    return f"{n} B"


class Library:
    def __init__(self, store):
        self.store = store

    def _unique(self, section: str, name: str) -> str:
        p = PurePosixPath(name)
        key, n = f"{section}/{name}", 1
        while self.store.exists(key):
            key = f"{section}/{p.stem} ({n}){p.suffix}"
            n += 1
        return key

    def list_files(self) -> pd.DataFrame:
        rows = []
        for e in self.store.list():
            section, _, name = e.key.partition("/")
            if section in SECTIONS and name and "/" not in name:
                rows.append({"Name": name, "Section": section, "Type": kind(name),
                             "Size": human_size(e.size), "Modified": e.modified,
                             "Bytes": e.size, "Key": e.key})
        df = pd.DataFrame(rows, columns=COLUMNS)
        return df.sort_values("Modified", ascending=False).reset_index(drop=True)

    def used_bytes(self) -> int:
        return sum(e.size for e in self.store.list())

    def save(self, section: str, name: str, data: bytes) -> str:
        if section not in SECTIONS:
            raise ValueError(f"Unknown section: {section}")
        if self.used_bytes() + len(data) > QUOTA_BYTES:
            raise QuotaExceeded(f"Storage limit of {config.FILE_QUOTA_MB:,} MB reached")
        key = self._unique(section, safe_name(name))
        self.store.write(key, data)
        return key

    def move(self, key: str, section: str) -> str:
        if section not in SECTIONS:
            raise ValueError(f"Unknown section: {section}")
        dst = self._unique(section, PurePosixPath(key).name)
        self.store.move(key, dst)
        return dst

    def rename(self, key: str, new_name: str) -> str:
        src = PurePosixPath(key)
        name = safe_name(new_name)
        if not PurePosixPath(name).suffix:
            name += src.suffix  # keep the extension if the user left it off
        if name == src.name:
            return key
        dst = self._unique(src.parent.as_posix(), name)
        self.store.move(key, dst)
        return dst

    def delete(self, key: str) -> None:
        self.store.delete(key)

    def delete_all(self) -> int:
        """Delete every document (settings such as the portfolio are kept)."""
        keys = self.list_files()["Key"].tolist()
        for key in keys:
            self.store.delete(key)
        return len(keys)

    # Small JSON settings (e.g. the portfolio) live under settings/, outside the sections.
    def load_json(self, name: str, default=None):
        key = f"settings/{safe_name(name)}"
        try:
            return json.loads(self.store.read(key)) if self.store.exists(key) else default
        except Exception:
            return default

    def save_json(self, name: str, value) -> None:
        self.store.write(f"settings/{safe_name(name)}", json.dumps(value, indent=2).encode())

    def read(self, key: str) -> bytes:
        return self.store.read(key)

    def export_zip(self) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for e in self.store.list():
                zf.writestr(e.key, self.store.read(e.key))
        return buf.getvalue()


# ---------------------------------------------------------------------------
# Previews (optional libraries; each returns None when the library is missing)
# ---------------------------------------------------------------------------
def excel_sheets(data: bytes) -> dict[str, pd.DataFrame] | None:
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return None
    return pd.read_excel(io.BytesIO(data), sheet_name=None, nrows=500)


def pptx_outline(data: bytes) -> list[tuple[int, str, list[str]]] | None:
    """(slide number, title, other text lines) for each slide."""
    try:
        from pptx import Presentation
    except ImportError:
        return None
    out = []
    for i, slide in enumerate(Presentation(io.BytesIO(data)).slides, start=1):
        title_shape = slide.shapes.title
        title = title_shape.text if title_shape is not None else ""
        lines = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape != title_shape:
                lines += [p.text for p in shape.text_frame.paragraphs if p.text.strip()]
        out.append((i, title, lines))
    return out


def pdf_supported() -> bool:
    try:
        import streamlit_pdf  # noqa: F401
        return True
    except ImportError:
        return False
