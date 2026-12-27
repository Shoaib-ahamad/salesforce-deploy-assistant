"""Safe ZIP archive extractor with zip-slip and zip-bomb protection."""

from __future__ import annotations

import io
import os
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from src.sources.locator import SourceDescriptor, SourceError, discover_salesforce_roots

DEFAULT_MAX_UPLOAD_BYTES = int(os.getenv("SFDA_MAX_UPLOAD_MB", "25")) * 1024 * 1024
DEFAULT_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB
DEFAULT_MAX_FILES = 5000


def _is_within_directory(base: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _validate_and_extract(
    zf: zipfile.ZipFile,
    dest: Path,
    *,
    max_uncompressed_bytes: int,
    max_files: int,
) -> None:
    infos = zf.infolist()
    if len(infos) > max_files:
        raise SourceError(
            f"ZIP archive contains too many entries ({len(infos)}; max {max_files})."
        )

    total_size = 0
    for info in infos:
        # Reject suspicious symlinks stored inside Unix ZIP metadata
        unix_mode = (info.external_attr >> 16) & 0o170000
        if unix_mode == 0o120000:
            raise SourceError(f"ZIP archive contains disallowed symlink entry: {info.filename}")

        total_size += max(info.file_size, 0)
        if total_size > max_uncompressed_bytes:
            mb = max_uncompressed_bytes // (1024 * 1024)
            raise SourceError(f"ZIP archive exceeds maximum uncompressed size ({mb} MB).")

        target = (dest / info.filename).resolve()
        if not _is_within_directory(dest, target):
            raise SourceError(f"Blocked unsafe ZIP entry path (zip-slip): {info.filename}")

        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info, "r") as src, target.open("wb") as out:
            remaining = max_uncompressed_bytes
            while True:
                chunk = src.read(65536)
                if not chunk:
                    break
                remaining -= len(chunk)
                if remaining < 0:
                    raise SourceError("ZIP archive exceeded uncompressed size limit during extraction.")
                out.write(chunk)


@contextmanager
def extract_zip_safely(
    source: bytes | str | Path,
    *,
    display_name: str = "uploaded.zip",
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
) -> Iterator[SourceDescriptor]:
    """Extract a ZIP archive safely into a temporary directory with guaranteed cleanup."""
    if isinstance(source, bytes):
        if len(source) > max_upload_bytes:
            mb = max_upload_bytes // (1024 * 1024)
            raise SourceError(f"Uploaded ZIP exceeds maximum size ({mb} MB).")
        if not source:
            raise SourceError("Uploaded ZIP file is empty.")
        zip_input: io.BytesIO | Path = io.BytesIO(source)
        label = display_name
    else:
        path = Path(source).resolve()
        if not path.is_file():
            raise SourceError(f"ZIP file not found: {path}")
        if path.stat().st_size > max_upload_bytes:
            mb = max_upload_bytes // (1024 * 1024)
            raise SourceError(f"ZIP file exceeds maximum size ({mb} MB).")
        zip_input = path
        label = path.name

    with tempfile.TemporaryDirectory(prefix="sfda_zip_") as tmp:
        dest = Path(tmp).resolve()
        try:
            with zipfile.ZipFile(zip_input, mode="r") as zf:
                _validate_and_extract(
                    zf,
                    dest,
                    max_uncompressed_bytes=max_uncompressed_bytes,
                    max_files=max_files,
                )
        except zipfile.BadZipFile as exc:
            raise SourceError("File is not a valid ZIP archive.") from exc
        except SourceError:
            raise
        except OSError as exc:
            raise SourceError(f"Failed to extract ZIP archive: {exc}") from exc

        _, detected_roots, _ = discover_salesforce_roots(dest)
        yield SourceDescriptor(
            source_type="upload",
            display_label=label,
            root_path=dest,
            detected_roots=detected_roots,
        )
