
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
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.document import Document
from app.models.user_profile import UserProfile
from app.services.storage import StorageError, delete_pdf, upload_pdf,create_signed_url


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
