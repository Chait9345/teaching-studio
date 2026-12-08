
from urllib.parse import quote
import httpx

from app.core.config import settings


class StorageError(Exception):
    pass


def _storage_url(path: str) -> str:
    bucket = quote(settings.SUPABASE_STORAGE_BUCKET, safe="")
    object_path = quote(path, safe="/")

    return (
        f"{settings.SUPABASE_URL.rstrip('/')}"
        f"/storage/v1/object/{bucket}/{object_path}"
    )


def _headers(access_token: str) -> dict[str, str]:
    return {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }


async def upload_pdf(
    *,
    access_token: str,
    storage_path: str,
    content: bytes,
) -> None:
    headers = {
        **_headers(access_token),
        "Content-Type": "application/pdf",
        "x-upsert": "false",
    }

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                _storage_url(storage_path),
                headers=headers,
                content=content,
            )
    except httpx.RequestError as exc:
        raise StorageError(
            "Could not connect to Supabase Storage"
        ) from exc

    if response.status_code not in (200, 201):
        raise StorageError(
            f"Supabase Storage upload failed "
            f"(HTTP {response.status_code})"
        )


async def delete_pdf(
    *,
    access_token: str,
    storage_path: str,
) -> None:
    headers = _headers(access_token)

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.delete(
                _storage_url(storage_path),
                headers=headers,
            )
    except httpx.RequestError as exc:
        raise StorageError(
            "Could not connect to Supabase Storage"
        ) from exc

    # A missing object is treated as already deleted.
    # This allows safe retries after partial failures.
    if response.status_code in (200, 204, 404):
        return

    raise StorageError(
        f"Supabase Storage deletion failed "
        f"(HTTP {response.status_code})"
    )
