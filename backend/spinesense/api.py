"""Local-only HTTP, WebSocket, and UDP entry points."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import pyarrow as pa
from pydantic import BaseModel, ConfigDict
from starlette.websockets import WebSocketDisconnect

from .ingest import UdpIngestProtocol
from .store import Store

logger = logging.getLogger(__name__)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConsentRequest(StrictModel):
    subject_id: str
    protocol_version: str


class SessionRequest(StrictModel):
    subject_id: str
    protocol_version: str
    consent_id: str | None = None
    data_origin: Literal["real", "synthetic"] = "real"
    firmware_version: str | None = None
    firmware_git_hash: str | None = None
    filter_parameters: dict[str, str | float | int | bool] | None = None
    calibration: dict[str, str | float | int | bool] | None = None
    placement: dict[str, str | float | int | bool] | None = None
    analysis_version: str | None = None
    synthetic_generator: str | None = None


class LiveHub:
    def __init__(self) -> None:
        self.queues: set[asyncio.Queue[dict[str, object]]] = set()
        self.dropped_updates = 0

    def publish(self, update: dict[str, object]) -> None:
        for queue in tuple(self.queues):
            if queue.full():
                try:
                    queue.get_nowait()
                    self.dropped_updates += 1
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(update)

    def subscribe(self) -> asyncio.Queue[dict[str, object]]:
        queue: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=256)
        self.queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, object]]) -> None:
        self.queues.discard(queue)


class Runtime:
    def __init__(self) -> None:
        data_dir = Path(
            os.environ.get("SPINESENSE_DATA_DIR", "./data")
        ).expanduser().resolve()
        self.store = Store(data_dir)
        self.api_token = self._load_or_create_token(data_dir / "api.token")
        active = [
            row["session_id"]
            for row in self.store.list_sessions()
            if row["status"] == "active"
        ]
        if len(active) > 1:
            raise RuntimeError("multiple active sessions exist in local storage")
        self.active_session_id: str | None = active[0] if active else None
        self.hub = LiveHub()
        self.ingestor = UdpIngestProtocol(
            self.store, lambda: self.active_session_id, self.hub.publish
        )
        if self.active_session_id:
            self.ingestor.begin_session(self.active_session_id)
        self.udp_transport: asyncio.DatagramTransport | None = None
        self.flush_task: asyncio.Task[None] | None = None
        self.storage_error: str | None = None

    @staticmethod
    def _load_or_create_token(path: Path) -> str:
        try:
            descriptor = os.open(
                path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
        except FileExistsError:
            token = path.read_text(encoding="utf-8").strip()
            if not token:
                raise RuntimeError(f"API token file is empty: {path}")
            path.chmod(0o600)
            return token

        token = secrets.token_urlsafe(32)
        try:
            os.write(descriptor, token.encode("ascii"))
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        return token

    async def start(self) -> None:
        host = os.environ.get("SPINESENSE_UDP_HOST", "127.0.0.1")
        port = int(os.environ.get("SPINESENSE_UDP_PORT", "9000"))
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: self.ingestor, local_addr=(host, port)
        )
        self.udp_transport = transport
        self.flush_task = asyncio.create_task(self._flush_loop())

    async def stop(self) -> None:
        try:
            if self.flush_task:
                self.flush_task.cancel()
                await self.flush_task
        except asyncio.CancelledError:
            pass
        finally:
            try:
                self.ingestor.flush()
            finally:
                if self.udp_transport:
                    self.udp_transport.close()

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                self.ingestor.flush()
            except (OSError, sqlite3.Error, pa.ArrowException, ValueError) as error:
                self.storage_error = f"{type(error).__name__}: {error}"
                logger.exception("Could not persist packet chunk; keeping it buffered")
            else:
                self.storage_error = None
            health = self.ingestor.health()
            health["storage_error"] = self.storage_error
            health["websocket_dropped_updates"] = self.hub.dropped_updates
            self.hub.publish(health)


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runtime = Runtime()
        app.state.runtime = runtime
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(
        title="SpineSense Studio API",
        version="0.1.0",
        description="Local-only research data ingestion and session API.",
        lifespan=lifespan,
    )
    bearer = HTTPBearer(auto_error=False)

    def runtime_from_request(request: Request) -> Runtime:
        return request.app.state.runtime

    def require_token(
        runtime: Runtime = Depends(runtime_from_request),
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> None:
        if (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not secrets.compare_digest(credentials.credentials, runtime.api_token)
        ):
            raise HTTPException(status_code=401, detail="valid bearer token required")

    @app.get("/health")
    def get_health(request: Request) -> dict[str, object]:
        runtime: Runtime = request.app.state.runtime
        health = runtime.ingestor.health()
        health["storage_error"] = runtime.storage_error
        health["websocket_dropped_updates"] = runtime.hub.dropped_updates
        return health

    @app.post("/api/consents", dependencies=[Depends(require_token)])
    async def create_consent(
        body: ConsentRequest, request: Request
    ) -> dict[str, str]:
        runtime: Runtime = request.app.state.runtime
        try:
            consent_id = runtime.store.create_consent(
                body.subject_id, body.protocol_version
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {"consent_id": consent_id}

    @app.post("/api/sessions", status_code=201, dependencies=[Depends(require_token)])
    async def create_session(
        body: SessionRequest, request: Request
    ) -> dict[str, object]:
        runtime: Runtime = request.app.state.runtime
        if runtime.active_session_id is not None:
            raise HTTPException(status_code=409, detail="a session is already active")
        try:
            session_id = runtime.store.create_session(
                subject_id=body.subject_id,
                protocol_version=body.protocol_version,
                consent_id=body.consent_id,
                data_origin=body.data_origin,
                firmware_version=body.firmware_version,
                firmware_git_hash=body.firmware_git_hash,
                filter_parameters=body.filter_parameters,
                calibration=body.calibration,
                placement=body.placement,
                analysis_version=body.analysis_version,
                synthetic_generator=body.synthetic_generator,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        runtime.active_session_id = session_id
        runtime.ingestor.begin_session(session_id)
        return runtime.store.get_session(session_id) or {}

    @app.get("/api/sessions")
    async def list_sessions(request: Request) -> list[dict[str, object]]:
        runtime: Runtime = request.app.state.runtime
        return runtime.store.list_sessions()

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str, request: Request) -> dict[str, object]:
        runtime: Runtime = request.app.state.runtime
        session = runtime.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        return session

    @app.post(
        "/api/sessions/{session_id}/stop",
        dependencies=[Depends(require_token)],
    )
    async def stop_session(session_id: str, request: Request) -> dict[str, str]:
        runtime: Runtime = request.app.state.runtime
        if runtime.active_session_id != session_id:
            raise HTTPException(status_code=409, detail="session is not active")
        runtime.ingestor.flush()
        if not runtime.store.stop_session(session_id):
            raise HTTPException(status_code=409, detail="session could not be stopped")
        runtime.active_session_id = None
        runtime.ingestor.end_session()
        return {"session_id": session_id, "status": "stopped"}

    @app.websocket("/ws/live")
    async def live(websocket: WebSocket) -> None:
        runtime: Runtime = websocket.app.state.runtime
        await websocket.accept()
        queue = runtime.hub.subscribe()
        try:
            while True:
                await websocket.send_json(await queue.get())
        except WebSocketDisconnect:
            pass
        finally:
            runtime.hub.unsubscribe(queue)

    return app


app = create_app()
