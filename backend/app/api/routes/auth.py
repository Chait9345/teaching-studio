
from typing import Any

from fastapi import APIRouter, Depends

from app.core.security import get_current_user


router = APIRouter()


@router.get("/me")
def get_me(
    current_user: dict[str, Any] = Depends(get_current_user),
):
    """
    Return the identity of the authenticated Supabase user.
    """

    return {
        "authenticated": True,
        "user": {
            "id": current_user["sub"],
            "email": current_user.get("email"),
            "role": current_user.get("role"),
        },
    }
