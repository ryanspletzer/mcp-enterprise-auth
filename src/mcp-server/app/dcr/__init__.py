"""DCR (Dynamic Client Registration) emulation module."""

from app.dcr.client_detector import ClientDetector, ClientType
from app.dcr.client_registry import ClientRegistry
from app.dcr.endpoints import DCR_MAX_BODY_SIZE_BYTES
from app.dcr.endpoints import router as dcr_router

__all__ = [
    "DCR_MAX_BODY_SIZE_BYTES",
    "ClientDetector",
    "ClientRegistry",
    "ClientType",
    "dcr_router",
]
