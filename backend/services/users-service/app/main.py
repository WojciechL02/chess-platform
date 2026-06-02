from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from app.db import User, get_async_session
from app.schemas import UserCreate, UserRead, UserUpdate
from app.users import auth_backend, current_active_user, fastapi_users
from app.routers.custom_router import router as custom_users_router


app = FastAPI(title="Users service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(
    fastapi_users.get_auth_router(auth_backend), prefix="/auth", tags=["auth"]
)
app.include_router(
    fastapi_users.get_register_router(UserRead, UserCreate),
    prefix="/auth",
    tags=["auth"],
)
app.include_router(
    fastapi_users.get_reset_password_router(),
    prefix="/auth",
    tags=["auth"],
)
app.include_router(
    fastapi_users.get_verify_router(UserRead),
    prefix="/auth",
    tags=["auth"],
)
app.include_router(
    fastapi_users.get_users_router(UserRead, UserUpdate),
    prefix="/users",
    tags=["users"],
)
app.include_router(custom_users_router)


@app.get("/health")
async def health():
    """Health check endpoint.

    Returns:
        dict: A dictionary containing the status.

    """
    return {"status": "ok"}


@app.get("/authenticated-route")
async def authenticated_route(user: User = Depends(current_active_user)):
    """An example of an authenticated route.

    Args:
        user (User): The currently active user.

    Returns:
        dict: A welcome message for the user.

    """
    return {"message": f"Hello {user.email}!"}
