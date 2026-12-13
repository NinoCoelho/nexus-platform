"""python -m nexus_platform_server — gateway na 18900 (loopback)."""

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "nexus_platform_server.app:create_app",
        factory=True,
        host="127.0.0.1",
        port=18900,
    )
