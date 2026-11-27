from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.auth.router import router as auth_router
from app.exceptions import DomainError
from app.users.router import router as users_router
from log import get_logger
from log.config import configure_logging
from log.http import LoggedFastAPI


logger = get_logger("service.lifecycle")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    logger.info("service_started")
    try:
        yield
    finally:
        logger.info("service_stopped")


app = LoggedFastAPI(lifespan=lifespan)


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


app.include_router(auth_router)
app.include_router(users_router)


if __name__ == "__main__":
    configure_logging()
    uvicorn.run("main:app", host="0.0.0.0", port=8080, log_config=None, access_log=False, reload=True)
