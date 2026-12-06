from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.availability import router as availability_router
from app.api.bookings import router as bookings_router
from app.api.locations import router as locations_router
from app.api.resources import router as resources_router
from app.api.rooms import router as rooms_router
from app.api.users import router as users_router
from app.api.windows import router as windows_router

app = FastAPI(
    title="Booking System API",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    swagger_ui_init_oauth={},
    swagger_ui_parameters={"persistAuthorization": True},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(users_router)
app.include_router(rooms_router)
app.include_router(locations_router)
app.include_router(resources_router)
app.include_router(bookings_router)
app.include_router(windows_router)
app.include_router(availability_router)
app.include_router(admin_router)


@app.get("/api/health")
async def health():
    return {"status": "ok"}
