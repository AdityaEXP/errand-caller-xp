import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI

from app.config import PORT, WS_URL
from app import db
from app.calls import routes, ws
from app.dev import phone


@asynccontextmanager
async def lifespan(app):
    await db.connect()
    yield
    await db.close()

app = FastAPI(lifespan=lifespan)
app.include_router(routes.router)
app.include_router(ws.router)
app.include_router(phone.router)


if __name__ == "__main__":
    print(f"Starting server on port {PORT}")
    print(f"WebSocket URL for Twilio: {WS_URL}")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
