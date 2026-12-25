import os

import uvicorn

from .server import create_app

if __name__ == "__main__":
    uvicorn.run(
        create_app(),
        host=os.environ.get("HOST", "127.0.0.1"),  # no login, so only this computer by default
        port=int(os.environ.get("PORT", "8000")),
        timeout_graceful_shutdown=2,
    )
