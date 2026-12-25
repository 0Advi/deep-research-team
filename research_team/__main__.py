import os
import sys

import uvicorn

from .auth import Auth
from .config import load_settings
from .server import create_app

if __name__ == "__main__":
    settings = load_settings()
    if not settings.local_only and not Auth(settings.data_dir).has_password():
        sys.exit(
            "Other computers could reach the app at this address, so it needs a password first. "
            "Run: python -m research_team.password"
        )
    uvicorn.run(
        create_app(settings),
        host=settings.bind_host,
        port=int(os.environ.get("PORT", "8000")),
        timeout_graceful_shutdown=2,
    )
