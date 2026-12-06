
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models import UserProfile


router = APIRouter()


@router.get("/me")
def get_my_profile(
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieve the authenticated user's profile.
    Create it automatically if it does not exist.
    """

    try:
        user_id = UUID(current_user["sub"])
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=401,
            detail="Invalid authenticated user ID.",
        )

    email = current_user.get("email")

    profile = db.get(UserProfile, user_id)

    if profile is None:
        profile = UserProfile(
            id=user_id,
            email=email,
        )
        db.add(profile)
    elif profile.email != email:
        profile.email = email

    try:
        db.commit()
        db.refresh(profile)
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve or create user profile.",
        )

    return {
        "id": str(profile.id),
        "email": profile.email,
        "display_name": profile.display_name,
        "created_at": profile.created_at,
        "updated_at": profile.updated_at,
    }
