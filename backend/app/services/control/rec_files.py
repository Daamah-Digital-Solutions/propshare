"""Attachments of the records sections, with their versions (EXP-4, FEE-6, AST-5, RGT-5, RGT-9,
LNK-6).

* Allowed: PDF, JPG / PNG / WebP photos, Word / Excel / PowerPoint (the .docx / .xlsx / .pptx
  formats, refused when they carry macros), CSV and plain text; at most 25 MB. Each is checked by
  its extension AND its content. The older binary Office formats (.doc / .xls) are refused: they
  can hide macros a check cannot see; save them as .docx / .xlsx.
* Scanned by ClamAV when a scanner is configured (``clamav_address``): a file it flags is refused,
  and so is any file while the scanner cannot be reached. With none configured the file's type and
  content are checked only, and the file says so (``scan_status``).
* Kept for good: a file is never deleted (the database refuses it); a new version supersedes it and
  the older versions stay listed with their dates.
* Every look at a file is in the audit log: opening it on screen needs the area's preview right,
  downloading it the area's download right.
* A document that needs approving (the rights section's) waits for a person whose role approves in
  that area; the date it was approved stays with that version.
"""

from __future__ import annotations

import hashlib
import io
import socket
import struct
import uuid
import zipfile
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.config import get_settings
from app.core.errors import AppError
from app.models import (
    CcFile,
    Expense,
    ExpensePayment,
    Provider,
    ProviderFee,
    RightsRecord,
    TechAsset,
    TechRenewal,
)
from app.services.control.access import Staff
from app.services.control.rec_common import as_uuid, day, iso, required, text, users
from app.services.integrations import storage

MAX_BYTES = 25 * 1024 * 1024
SECTION_AREA = {
    "expense": "costs",
    "fee": "costs",
    "provider": "costs",
    "asset": "tech",
    "renewal": "tech",
    "right": "rights",
}
SECTION_MODEL = {
    "expense": Expense,
    "fee": ProviderFee,
    "provider": Provider,
    "asset": TechAsset,
    "renewal": TechRenewal,
    "right": RightsRecord,
}
# document types offered per section; a section takes only its own
DOC_TYPES: dict[str, tuple[str, ...]] = {
    "expense": (
        "invoice",
        "receipt",
        "contract",
        "transfer_proof",
        "purchase_order",
        "payment_proof",
        "other",
    ),
    "fee": ("invoice", "provider_statement", "payment_proof", "refund_note", "other"),
    "provider": ("contract", "price_agreement", "provider_statement", "other"),
    "asset": ("contract", "invoice", "licence", "technical_document", "backup_report", "other"),
    "renewal": ("invoice", "payment_proof", "renewal_confirmation", "cancellation_proof", "other"),
    "right": (
        "development_contract",
        "rights_assignment",
        "handover_minutes",
        "licence_agreement",
        "maintenance_agreement",
        "registration_certificate",
        "account_transfer_proof",
        "invoice",
        "correspondence",
        "other",
    ),
}
# sections whose documents are approved by a person before they count
NEEDS_REVIEW = {"right"}

_TYPES = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "csv": "text/csv",
    "txt": "text/plain",
}
_OOXML_PART = {"docx": "word/", "xlsx": "xl/", "pptx": "ppt/"}
# shown on screen (opened in the browser): the rest is downloaded only
PREVIEWABLE = {"application/pdf", "image/jpeg", "image/png", "image/webp", "text/plain", "text/csv"}


def _refuse_type() -> AppError:
    return AppError(
        "UNSUPPORTED_FILE_TYPE",
        "Upload a PDF, a photo (JPG, PNG, WebP), a Word, Excel or PowerPoint file (.docx, .xlsx,"
        " .pptx), a CSV or a text file.",
        status_code=415,
    )


def checked(filename: str | None, data: bytes) -> tuple[str, str]:
    """(the name to show, its content type) of an upload that passes the type checks."""
    if not data:
        raise AppError("EMPTY_FILE", "The file is empty.", status_code=422)
    if len(data) > MAX_BYTES:
        raise AppError("FILE_TOO_LARGE", "The file is larger than 25 MB.", status_code=413)
    name = (filename or "document").replace("\\", "/").split("/")[-1].strip()
    name = "".join(ch for ch in name if ch.isprintable())[:200] or "document"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in _TYPES:
        raise _refuse_type()
    ok = False
    if ext == "pdf":
        ok = data.startswith(b"%PDF")
    elif ext in ("jpg", "jpeg"):
        ok = data.startswith(b"\xff\xd8\xff")
    elif ext == "png":
        ok = data.startswith(b"\x89PNG\r\n\x1a\n")
    elif ext == "webp":
        ok = data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    elif ext in _OOXML_PART:
        ok = _ooxml(data, _OOXML_PART[ext])
    elif ext in ("csv", "txt"):
        try:
            data.decode("utf-8-sig")
            ok = b"\x00" not in data
        except UnicodeDecodeError:
            ok = False
    if not ok:
        raise _refuse_type()
    return name, _TYPES[ext]


def _ooxml(data: bytes, part: str) -> bool:
    if not data.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
    except (zipfile.BadZipFile, ValueError, OSError):
        return False
    if "[Content_Types].xml" not in names or not any(n.startswith(part) for n in names):
        return False
    if any(n.lower().endswith("vbaproject.bin") for n in names):
        raise AppError(
            "FILE_HAS_MACROS",
            "This file carries macros. Save it without them and upload it again.",
            status_code=415,
        )
    return True


def scan(data: bytes) -> str:
    """'clean' when the scanner passed it, 'type_checked' when there is no scanner."""
    address = (get_settings().clamav_address or "").strip()
    if not address:
        return "type_checked"
    host, _, port = address.rpartition(":")
    try:
        with socket.create_connection((host or "127.0.0.1", int(port or 3310)), timeout=30) as s:
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 64 * 1024):
                chunk = data[i : i + 64 * 1024]
                s.sendall(struct.pack("!L", len(chunk)) + chunk)
            s.sendall(struct.pack("!L", 0))
            answer = b""
            while not answer.endswith(b"\0"):
                part = s.recv(4096)
                if not part:
                    break
                answer += part
    except (OSError, ValueError):
        raise AppError(
            "SCANNER_UNAVAILABLE",
            "The virus scanner cannot be reached, so the file was not accepted. Try again later.",
            status_code=503,
        ) from None
    reply = answer.rstrip(b"\0").decode("utf-8", "replace")
    if reply.endswith("OK"):
        return "clean"
    if "FOUND" in reply:
        raise AppError(
            "VIRUS_FOUND",
            "The virus scanner flagged this file. It was not accepted.",
            status_code=422,
        )
    raise AppError(
        "SCANNER_UNAVAILABLE",
        "The virus scanner could not check the file, so it was not accepted. Try again later.",
        status_code=503,
    )


async def record_of(session: AsyncSession, section: str, record_id: Any) -> Any:
    if section not in SECTION_MODEL:
        raise AppError("CC_NOT_FOUND", "Record not found.", status_code=404)
    rid = as_uuid(record_id)
    row = None if rid is None else await session.get(SECTION_MODEL[section], rid)
    if row is None:
        raise AppError("CC_NOT_FOUND", "Record not found.", status_code=404)
    return row


def file_dict(f: CcFile, people: dict[uuid.UUID, dict[str, Any]] | None = None) -> dict[str, Any]:
    people = people or {}
    return {
        "id": str(f.id),
        "ref": f.ref,
        "section": f.section,
        "record_id": str(f.record_id),
        "payment_id": iso(f.payment_id),
        "doc_group": str(f.doc_group),
        "version": f.version,
        "is_current": f.is_current,
        "doc_type": f.doc_type,
        "title": f.title,
        "doc_number": f.doc_number,
        "doc_date": iso(f.doc_date),
        "expires_on": iso(f.expires_on),
        "filename": f.filename,
        "content_type": f.content_type,
        "size": f.size,
        "sha256": f.sha256,
        "scan_status": f.scan_status,
        "review_status": f.review_status,
        "reviewed_by": people.get(f.reviewed_by) if f.reviewed_by else None,
        "reviewed_at": iso(f.reviewed_at),
        "review_note": f.review_note,
        "note": f.note,
        "uploaded_by": people.get(f.uploaded_by) if f.uploaded_by else None,
        "uploaded_at": iso(f.uploaded_at),
        "previewable": f.content_type in PREVIEWABLE,
    }


async def files_of(
    session: AsyncSession, staff: Staff, section: str, record_id: uuid.UUID
) -> list[dict[str, Any]]:
    """A record's documents, every version, newest first within each document."""
    staff.require(SECTION_AREA[section])
    rows = list(
        await session.scalars(
            select(CcFile)
            .where(CcFile.section == section, CcFile.record_id == record_id)
            .order_by(CcFile.uploaded_at.desc(), CcFile.version.desc())
        )
    )
    people = await users(session, {r.uploaded_by for r in rows} | {r.reviewed_by for r in rows})
    return [file_dict(r, people) for r in rows]


async def upload(
    session: AsyncSession,
    staff: Staff,
    *,
    section: str,
    record_id: Any,
    filename: str | None,
    data: bytes,
    meta: dict[str, Any],
    ip: str | None,
) -> dict[str, Any]:
    """Attach a document to a record, or a new version of one (``meta["replaces"]``: the file
    it replaces; the older version stays, no longer current)."""
    if section not in SECTION_AREA:
        raise AppError("CC_NOT_FOUND", "Record not found.", status_code=404)
    area = SECTION_AREA[section]
    staff.require(area, act=True)
    record = await record_of(session, section, record_id)
    name, content_type = checked(filename, data)
    doc_type = meta.get("doc_type") or "other"
    if doc_type not in DOC_TYPES[section]:
        raise AppError(
            "CC_BAD_CHOICE", "Document type: pick one of the given values.", status_code=422
        )
    payment_id = as_uuid(meta.get("payment_id"), "Payment")
    if payment_id is not None:
        pay = await session.get(ExpensePayment, payment_id)
        if section != "expense" or pay is None or pay.expense_id != record.id:
            raise AppError("CC_NOT_FOUND", "Payment not found.", status_code=404)
    replaces = as_uuid(meta.get("replaces"), "Document")
    version, group = 1, uuid.uuid4()
    if replaces is not None:
        old = (
            await session.execute(select(CcFile).where(CcFile.id == replaces).with_for_update())
        ).scalar_one_or_none()
        if old is None or old.section != section or old.record_id != record.id:
            raise AppError("CC_NOT_FOUND", "Document not found.", status_code=404)
        if not old.is_current:
            raise AppError(
                "CC_NOT_CURRENT",
                "A newer version of this document is already there.",
                status_code=409,
            )
        latest = await session.scalar(
            select(func.max(CcFile.version)).where(CcFile.doc_group == old.doc_group)
        )
        version, group = int(latest or 0) + 1, old.doc_group
        old.is_current = False
        await session.flush()
    scan_status = scan(data)
    digest = hashlib.sha256(data).hexdigest()
    ext = name.rsplit(".", 1)[-1].lower()
    file_id = uuid.uuid4()
    key = f"cc-records/{section}/{record.id}/{file_id}.{ext}"
    storage.save(key, data, content_type)
    row = CcFile(
        id=file_id,
        section=section,
        record_id=record.id,
        payment_id=payment_id,
        doc_group=group,
        version=version,
        is_current=True,
        doc_type=doc_type,
        title=required(meta.get("title") or name, "Document name", 200),
        doc_number=text(meta.get("doc_number"), 120),
        doc_date=day(meta.get("doc_date"), "Document date"),
        expires_on=day(meta.get("expires_on"), "Expiry date"),
        filename=name,
        content_type=content_type,
        size=len(data),
        sha256=digest,
        storage_key=key,
        scan_status=scan_status,
        review_status="pending" if section in NEEDS_REVIEW else "not_needed",
        note=text(meta.get("note"), 2000),
        uploaded_by=staff.user_id,
    )
    session.add(row)
    await session.flush()
    await write_audit(
        session,
        action="cc.file_uploaded",
        entity_type=f"cc_{section}",
        entity_id=str(record.id),
        actor_id=staff.user_id,
        after={
            "file": row.ref,
            "doc_type": doc_type,
            "version": version,
            "filename": name,
            "size": len(data),
            "sha256": digest,
            "scan": scan_status,
            "replaces": str(replaces) if replaces else None,
        },
        ip=ip,
    )
    people = await users(session, {staff.user_id})
    return file_dict(row, people)


async def _file(session: AsyncSession, file_id: Any, *, lock: bool = False) -> CcFile:
    fid = as_uuid(file_id, "Document")
    q = select(CcFile).where(CcFile.id == fid)
    row = (await session.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if row is None:
        raise AppError("CC_NOT_FOUND", "Document not found.", status_code=404)
    return row


def disposition(kind: str, filename: str) -> str:
    """inline / attachment with the name, safe for any characters (RFC 6266)."""
    ascii_name = "".join(
        c if c.isascii() and c.isprintable() and c not in '"\\;' else "_" for c in filename
    )
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


async def open_file(
    session: AsyncSession, staff: Staff, file_id: Any, *, download: bool, ip: str | None
) -> tuple[bytes, str, str]:
    """(bytes, content type, Content-Disposition) of a document; the look is logged."""
    row = await _file(session, file_id)
    area = SECTION_AREA[row.section]
    if download:
        staff.require(area)
        staff.require_export(area)
    else:
        staff.require_preview(area)
        if row.content_type not in PREVIEWABLE:
            raise AppError(
                "CC_NOT_PREVIEWABLE",
                "This file cannot be shown on screen. Download it.",
                status_code=409,
            )
    try:
        data = storage.load(row.storage_key)
    except storage.StorageNotFound:
        raise AppError(
            "CC_FILE_MISSING", "The file is missing from storage.", status_code=410
        ) from None
    await write_audit(
        session,
        action="cc.file_downloaded" if download else "cc.file_previewed",
        entity_type=f"cc_{row.section}",
        entity_id=str(row.record_id),
        actor_id=staff.user_id,
        after={"file": row.ref, "version": row.version, "filename": row.filename},
        ip=ip,
    )
    return data, row.content_type, disposition("attachment" if download else "inline", row.filename)


async def review(
    session: AsyncSession, staff: Staff, file_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Approve or reject a document waiting for review (the rights section's)."""
    row = await _file(session, file_id, lock=True)
    area = SECTION_AREA[row.section]
    staff.require_approve(area)
    if row.review_status != "pending":
        raise AppError(
            "CC_NOT_PENDING", "This document is not waiting for review.", status_code=409
        )
    if not row.is_current:
        raise AppError(
            "CC_NOT_CURRENT", "A newer version of this document is already there.", status_code=409
        )
    decision = body.get("decision")
    if decision not in ("approved", "rejected"):
        raise AppError("CC_BAD_CHOICE", "Approve or reject the document.", status_code=422)
    note = text(body.get("note"), 2000)
    if decision == "rejected" and not note:
        raise AppError("CC_MISSING", "Say why the document is rejected.", status_code=422)
    row.review_status, row.reviewed_by, row.reviewed_at, row.review_note = (
        decision,
        staff.user_id,
        func.now(),
        note,
    )
    await session.flush()
    await session.refresh(row)
    await write_audit(
        session,
        action="cc.file_reviewed",
        entity_type=f"cc_{row.section}",
        entity_id=str(row.record_id),
        actor_id=staff.user_id,
        before={"review": "pending"},
        after={"file": row.ref, "version": row.version, "review": decision, "note": note},
        ip=ip,
    )
    people = await users(session, {row.uploaded_by, row.reviewed_by})
    return file_dict(row, people)


async def counts(session: AsyncSession, section: str, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """How many current documents each record has."""
    if not ids:
        return {}
    rows = await session.execute(
        select(CcFile.record_id, func.count())
        .where(CcFile.section == section, CcFile.record_id.in_(ids), CcFile.is_current)
        .group_by(CcFile.record_id)
    )
    return {r[0]: int(r[1]) for r in rows.all()}
