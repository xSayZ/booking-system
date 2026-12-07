from fastapi import APIRouter, Depends

from app.core.dependencies import get_current_user
from app.models.user import User

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/me")
async def get_me(current_user: User = Depends(get_current_user)):
    return user_profile(current_user)


def user_profile(current_user: User) -> dict:
    """The signed-in user as the frontend sees it (`/me` and the magic-link exchange)."""
    return {
        "id": str(current_user.id),
        "email": current_user.email,
        "name": current_user.name,
        "locale": current_user.locale,
        "department": current_user.department,
        "verksamhet": current_user.verksamhet,
        "phone": current_user.phone,
        "is_admin": current_user.is_admin,
        "is_super_admin": current_user.is_super_admin,
        "default_location_id": str(current_user.default_location_id)
        if current_user.default_location_id
        else None,
    }
