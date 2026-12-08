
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
    if response.status_code in (200, 204, 404):
        return

    raise StorageError(
        f"Supabase Storage deletion failed "
        f"(HTTP {response.status_code})"
    )



async def create_signed_url(
    *,
    access_token: str,
    storage_path: str,
    expires_in: int = 300,
) -> str:
    """
    Generate a time-limited URL for a private Storage object.
    """

    if not 1 <= expires_in <= 3600:
        raise ValueError(
            "Signed URL expiry must be between 1 and 3600 seconds."
        )

    bucket = quote(settings.SUPABASE_STORAGE_BUCKET, safe="")
    object_path = quote(storage_path, safe="/")

    endpoint = (
        f"{settings.SUPABASE_URL.rstrip('/')}"
        f"/storage/v1/object/sign/{bucket}/{object_path}"
    )

    headers = {
        **_headers(access_token),
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                endpoint,
                headers=headers,
                json={"expiresIn": expires_in},
            )
    except httpx.RequestError as exc:
        raise StorageError(
            "Could not connect to Supabase Storage"
        ) from exc

    if response.status_code != 200:
        raise StorageError(
            "Supabase Storage could not generate a signed URL "
            f"(HTTP {response.status_code})"
        )

    try:
        data = response.json()
        signed_path = data["signedURL"]

        if (
            not isinstance(signed_path, str)
            or not signed_path.startswith("/object/sign/")
        ):
            raise ValueError("Invalid signed URL response")

    except (ValueError, KeyError, TypeError) as exc:
        raise StorageError(
            "Supabase Storage returned an invalid signed URL response."
        ) from exc

    return (
        f"{settings.SUPABASE_URL.rstrip('/')}"
        f"/storage/v1{signed_path}"
    )


async def download_pdf(
    *,
    access_token: str,
    storage_path: str,
) -> bytes:
    """Download a user's private PDF using their own Supabase JWT."""
    headers = _headers(access_token)

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.get(
                _storage_url(storage_path),
                headers=headers,
            )
    except httpx.RequestError as exc:
        raise StorageError(
            "Could not connect to Supabase Storage"
        ) from exc

    if response.status_code != 200:
        raise StorageError(
            f"Supabase Storage download failed (HTTP {response.status_code})"
        )

    return response.content
