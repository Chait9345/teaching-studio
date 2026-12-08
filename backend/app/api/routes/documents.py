
import logging
import uuid
from pathlib import PurePosixPath

import pymupdf
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.document import Document
from app.models.document_page import DocumentPage
from app.models.user_profile import UserProfile
from app.services.storage import StorageError, create_signed_url, delete_pdf, download_pdf, upload_pdf
from app.services.pdf_extraction import PDFExtractionError, extract_pdf_pages
from app.services.math_ocr import MathOCRError, recognize_page_math


router = APIRouter()
logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 50 * 1024 * 1024

ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/octet-stream",
}


def get_safe_filename(filename: str | None) -> str:
    if not filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A filename is required.",
        )

    safe_name = filename.replace("\\", "/").split("/")[-1].strip()

    if not safe_name or len(safe_name) > 255:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename.",
        )

    if PurePosixPath(safe_name).suffix.lower() != ".pdf":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF files are allowed.",
        )

    return safe_name


async def read_limited_file(file: UploadFile) -> bytes:
    content = bytearray()

    while True:
        chunk = await file.read(1024 * 1024)

        if not chunk:
            break

        content.extend(chunk)

        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="PDF exceeds the maximum allowed size of 50 MB.",
            )

    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded file is empty.",
        )

    return bytes(content)


def get_access_token(request: Request) -> str:
    authorization = request.headers.get("Authorization", "")
    scheme, separator, token = authorization.partition(" ")

    if (
        not separator
        or scheme.lower() != "bearer"
        or not token.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid bearer token is required.",
        )

    return token.strip()


# ============================================================
# POST /upload
# Upload a PDF to Supabase Storage and save its metadata.
# ============================================================

@router.post(
    "/upload",
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        user_id = uuid.UUID(current_user["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user.",
        )

    profile = db.get(UserProfile, user_id)

    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User profile not found. Please sign in again.",
        )

    safe_filename = get_safe_filename(file.filename)

    if file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="The uploaded file must be a PDF.",
        )

    try:
        content = await read_limited_file(file)

        # Validate PDF structure and extract page count.
        try:
            pdf = pymupdf.open(
                stream=content,
                filetype="pdf",
            )

            try:
                if pdf.needs_pass:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Password-protected PDFs are not supported.",
                    )

                page_count = pdf.page_count

                if page_count < 1:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="The PDF contains no pages.",
                    )
            finally:
                pdf.close()

        except HTTPException:
            raise
        except (
            pymupdf.FileDataError,
            RuntimeError,
            ValueError,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The uploaded file is not a valid PDF.",
            )

        document_id = uuid.uuid4()

        storage_path = (
            f"{user_id}/source-pdfs/{document_id}.pdf"
        )

        access_token = get_access_token(request)

        # Upload to private Supabase Storage.
        try:
            await upload_pdf(
                access_token=access_token,
                storage_path=storage_path,
                content=content,
            )
        except StorageError:
            logger.exception("Supabase Storage upload failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not upload the document to storage.",
            )

        document = Document(
            id=document_id,
            user_id=user_id,
            filename=safe_filename,
            storage_path=storage_path,
            file_size=len(content),
            mime_type="application/pdf",
            page_count=page_count,
            status="uploaded",
        )

        db.add(document)

        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()

            logger.exception(
                "Database save failed for document %s",
                document_id,
            )

            # Remove uploaded object if DB persistence fails.
            try:
                await delete_pdf(
                    access_token=access_token,
                    storage_path=storage_path,
                )
            except StorageError:
                logger.exception(
                    "Storage cleanup failed for document %s",
                    document_id,
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Document metadata could not be saved.",
            )

        db.refresh(document)

        return {
            "message": "Document uploaded successfully.",
            "document": {
                "id": str(document.id),
                "filename": document.filename,
                "file_size": document.file_size,
                "mime_type": document.mime_type,
                "page_count": document.page_count,
                "status": document.status,
                "created_at": document.created_at,
            },
        }

    finally:
        await file.close()


# ============================================================
# GET /
# List the authenticated user's documents with pagination.
# ============================================================

@router.get("/")
def list_documents(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    List documents belonging to the authenticated user.

    Supports pagination and returns newest documents first.
    """

    try:
        user_id = uuid.UUID(current_user["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user.",
        )

    try:
        # Count only this user's documents.
        count_statement = (
            select(func.count())
            .select_from(Document)
            .where(Document.user_id == user_id)
        )

        total = db.scalar(count_statement) or 0

        # Fetch this user's documents with pagination.
        documents_statement = (
            select(Document)
            .where(Document.user_id == user_id)
            .order_by(
                Document.created_at.desc(),
                Document.id.desc(),
            )
            .offset(skip)
            .limit(limit)
        )

        documents = db.scalars(documents_statement).all()

        return {
            "items": [
                {
                    "id": str(document.id),
                    "filename": document.filename,
                    "file_size": document.file_size,
                    "mime_type": document.mime_type,
                    "page_count": document.page_count,
                    "status": document.status,
                    "created_at": document.created_at,
                    "updated_at": document.updated_at,
                }
                for document in documents
            ],
            "total": total,
            "skip": skip,
            "limit": limit,
        }

    except SQLAlchemyError:
        logger.exception(
            "Failed to list documents for user %s",
            user_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to retrieve documents.",
        )

# ============================================================
# GET /{document_id}/preview
# Generate a temporary URL for viewing a private PDF.
# ============================================================

@router.get("/{document_id}/preview")
async def preview_document(
    document_id: uuid.UUID,
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Generate a temporary signed URL for an authenticated
    user's own PDF document.
    """

    try:
        user_id = uuid.UUID(current_user["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user.",
        )

    # Verify document ownership before generating the URL.
    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    access_token = get_access_token(request)

    try:
        signed_url = await create_signed_url(
            access_token=access_token,
            storage_path=document.storage_path,
            expires_in=300,
        )

    except StorageError:
        logger.exception(
            "Preview URL generation failed for document %s",
            document_id,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not generate the document preview URL.",
        )

    return {
        "document_id": str(document.id),
        "filename": document.filename,
        "page_count": document.page_count,
        "preview_url": signed_url,
        "expires_in": 300,
    }


# ============================================================
# DELETE /{document_id}
# Delete the PDF from Supabase Storage and its DB record.
# ============================================================

@router.delete("/{document_id}")
async def delete_document(
    document_id: uuid.UUID,
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Delete an authenticated user's document from Storage
    and PostgreSQL.
    """

    try:
        user_id = uuid.UUID(current_user["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user.",
        )

    # Find the document using BOTH its ID and owner ID.
    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    access_token = get_access_token(request)

    # Delete the original PDF from private Supabase Storage.
    try:
        await delete_pdf(
            access_token=access_token,
            storage_path=document.storage_path,
        )
    except StorageError:
        logger.exception(
            "Storage deletion failed for document %s",
            document_id,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not delete the document from storage.",
        )

    # Delete metadata only after Storage deletion succeeds.
    try:
        db.delete(document)
        db.commit()

    except SQLAlchemyError:
        db.rollback()

        logger.exception(
            "Database deletion failed for document %s",
            document_id,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "The PDF was removed from storage, "
                "but its database record could not be deleted. "
                "Retry the deletion."
            ),
        )

    return {
        "message": "Document deleted successfully.",
        "document_id": str(document_id),
    }


# ============================================================
# POST /{document_id}/extract
# Extract native PDF text and persist one record per page.
# ============================================================

@router.post("/{document_id}/extract")
async def extract_document_text(
    document_id: uuid.UUID,
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Extract native text from each page of the authenticated user's PDF."""
    try:
        user_id = uuid.UUID(current_user["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user.",
        )

    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    access_token = get_access_token(request)

    try:
        pdf_content = await download_pdf(
            access_token=access_token,
            storage_path=document.storage_path,
        )
    except StorageError:
        logger.exception("Could not download PDF %s for extraction", document_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not retrieve the PDF from private storage.",
        )

    try:
        extracted_pages = extract_pdf_pages(pdf_content)
    except PDFExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )

    if len(extracted_pages) != document.page_count:
        logger.warning(
            "PDF page count changed during extraction for document %s: stored=%s extracted=%s",
            document_id,
            document.page_count,
            len(extracted_pages),
        )

    try:
        # Re-running extraction replaces the previous page results atomically.
        db.execute(
            delete(DocumentPage).where(DocumentPage.document_id == document_id)
        )
        db.add_all([
            DocumentPage(document_id=document_id, **page_data)
            for page_data in extracted_pages
        ])
        document.status = "extracted"
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not persist extracted pages for %s", document_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Extracted text could not be saved.",
        )

    pages_with_text = sum(1 for page in extracted_pages if page["has_text"])
    pages_likely_needing_ocr = sum(
        1 for page in extracted_pages if page["likely_needs_ocr"]
    )
    total_characters = sum(page["char_count"] for page in extracted_pages)

    return {
        "document_id": str(document.id),
        "filename": document.filename,
        "status": document.status,
        "page_count": len(extracted_pages),
        "pages_with_text": pages_with_text,
        "pages_likely_needing_ocr": pages_likely_needing_ocr,
        "total_characters": total_characters,
        "extraction_method": "native_text",
        "message": "Native PDF text extraction completed. OCR has not been run.",
    }


# ============================================================
# POST /{document_id}/math-ocr/{page_number}
# Preview visual OCR candidates without modifying native extraction.
# ============================================================

@router.post("/{document_id}/math-ocr/{page_number}")
async def preview_math_ocr(
    document_id: uuid.UUID,
    page_number: int,
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Run optional visual OCR on one page; results always require teacher review."""
    try:
        user_id = uuid.UUID(current_user["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user.",
        )

    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    if page_number < 1 or page_number > document.page_count:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Page number is outside the document.",
        )

    access_token = get_access_token(request)
    try:
        pdf_content = await download_pdf(
            access_token=access_token,
            storage_path=document.storage_path,
        )
    except StorageError:
        logger.exception("Could not download PDF %s for math OCR", document_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not retrieve the PDF from private storage.",
        )

    try:
        result = await run_in_threadpool(
            recognize_page_math, pdf_content, page_number
        )
    except MathOCRError as exc:
        logger.exception("Visual math OCR failed for document %s page %s", document_id, page_number)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )

    result["document_id"] = str(document_id)
    result["filename"] = document.filename
    return result


# ============================================================
# GET /{document_id}/pages
# Retrieve persisted page-level extraction results.
# ============================================================

@router.get("/{document_id}/pages")
def get_document_pages(
    document_id: uuid.UUID,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return page-level extracted text for an owned document."""
    try:
        user_id = uuid.UUID(current_user["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user.",
        )

    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    count_statement = (
        select(func.count())
        .select_from(DocumentPage)
        .where(DocumentPage.document_id == document_id)
    )
    total = db.scalar(count_statement) or 0

    page_statement = (
        select(DocumentPage)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number.asc())
        .offset(skip)
        .limit(limit)
    )
    pages = db.scalars(page_statement).all()

    return {
        "document_id": str(document_id),
        "items": [
            {
                "page_number": page.page_number,
                "text": page.text_content,
                "char_count": page.char_count,
                "has_text": page.has_text,
                "likely_needs_ocr": page.likely_needs_ocr,
                "extraction_method": page.extraction_method,
            }
            for page in pages
        ],
        "total": total,
        "skip": skip,
        "limit": limit,
    }
