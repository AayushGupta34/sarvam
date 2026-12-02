from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from . import pipeline as ins
from .db import Feed, Inspection, SessionLocal, init_db
from .feeds import FeedKind, FeedRole, hub
from .settings import settings

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class ShopfloorSockets:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def broadcast(self, event: dict) -> None:
        for ws in list(self.clients):
            try:
                await ws.send_json(event)
            except (WebSocketDisconnect, RuntimeError):
                self.clients.discard(ws)


sockets = ShopfloorSockets()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="EMS Inspection", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
                   allow_methods=["*"], allow_headers=["*"])
app.mount("/samples", StaticFiles(directory=settings.data_dir / "sample_pcbs"), name="samples")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "yolo_active": ins.sample_inspector().yolo.active}


class InspectRequest(BaseModel):
    case_id: str


async def _finish(serial: str, source: str, result) -> dict:
    inspection_id = ins.save(serial, source, result)
    payload = {"id": inspection_id, "serial": serial, "source": source, **result.model_dump(mode="json")}
    await sockets.broadcast({"type": "inspection", "inspection": payload})
    return payload


def _inspect_error(exc: Exception) -> HTTPException:
    return HTTPException(422, f"could not align this image to the reference board: {exc}")


@app.get("/api/cases")
def cases() -> list[dict]:
    return ins.list_cases()


@app.post("/api/inspect")
async def inspect_case(body: InspectRequest) -> dict:
    try:
        test, xray, serial = ins.load_case(body.case_id)
    except FileNotFoundError:
        raise HTTPException(404, "unknown case") from None
    recurrence = ins.recurrence_counts()
    result = await asyncio.to_thread(ins.sample_inspector().inspect, test, xray, None, recurrence)
    payload = await _finish(serial, body.case_id, result)
    return {**payload, "images": {"golden": "/samples/golden.jpg", "test": f"/samples/{body.case_id}/test.jpg",
                                  "xray": f"/samples/{body.case_id}/xray.png"}}


@app.get("/api/inspections")
def inspections(limit: int = Query(50, le=500)) -> list[dict]:
    with SessionLocal() as db:
        rows = db.scalars(select(Inspection).order_by(desc(Inspection.id)).limit(limit)).all()
        return [{"id": r.id, "serial": r.serial, "source": r.source, "verdict": r.verdict,
                 "created_at": r.created_at.isoformat(), "result": r.result} for r in rows]


class FeedCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: FeedKind
    role: FeedRole = "aoi_top"


def _feed_json(feed: Feed) -> dict:
    return {"id": feed.id, "name": feed.name, "kind": feed.kind, "role": feed.role, **hub.state(feed.id).status()}


@app.get("/api/feeds")
def list_feeds() -> list[dict]:
    with SessionLocal() as db:
        return [_feed_json(f) for f in db.scalars(select(Feed).order_by(Feed.created_at))]


@app.post("/api/feeds")
def create_feed(body: FeedCreate) -> dict:
    feed = Feed(id=uuid.uuid4().hex[:12], name=body.name, kind=body.kind, role=body.role)
    with SessionLocal() as db:
        db.add(feed)
        db.commit()
    return _feed_json(feed)


@app.delete("/api/feeds/{feed_id}")
def delete_feed(feed_id: str) -> dict:
    with SessionLocal() as db:
        feed = db.get(Feed, feed_id)
        if feed is None:
            raise HTTPException(404, "not found")
        db.delete(feed)
        db.commit()
    hub.states.pop(feed_id, None)
    return {"deleted": feed_id}


def _require_feed(feed_id: str) -> None:
    with SessionLocal() as db:
        if db.get(Feed, feed_id) is None:
            raise HTTPException(404, "unknown feed")


@app.get("/api/feeds/{feed_id}/latest.jpg")
def latest_frame(feed_id: str) -> Response:
    frame = hub.state(feed_id).frame
    if frame is None:
        raise HTTPException(404, "no frame yet")
    return Response(frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/feeds/{feed_id}/stream.mjpg")
def stream_frames(feed_id: str) -> StreamingResponse:
    _require_feed(feed_id)
    return StreamingResponse(hub.stream(feed_id), media_type="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/feeds/{feed_id}/golden")
def capture_golden(feed_id: str) -> dict:
    image = hub.latest_image(feed_id)
    if image is None:
        raise HTTPException(409, "no frame from this feed yet")
    hub.state(feed_id).golden = image
    return {"has_golden": True}


class FeedInspect(BaseModel):
    serial: str = Field(default_factory=lambda: f"LIVE-{int(time.time())}", max_length=64)
    use_sample_board: bool = False


@app.post("/api/feeds/{feed_id}/inspect")
async def inspect_feed(feed_id: str, body: FeedInspect) -> dict:
    image = hub.latest_image(feed_id)
    if image is None:
        raise HTTPException(409, "no frame from this feed yet")
    golden = hub.state(feed_id).golden
    if golden is None and not body.use_sample_board:
        raise HTTPException(409, "capture a golden frame from this feed first")
    inspector = ins.sample_inspector() if body.use_sample_board else ins.live_inspector(golden)
    try:
        result = await asyncio.to_thread(inspector.inspect, image)
    except RuntimeError as exc:
        raise _inspect_error(exc) from exc
    return await _finish(body.serial, f"feed:{feed_id}", result)


@app.websocket("/ws/ingest/{feed_id}")
async def ingest(ws: WebSocket, feed_id: str) -> None:
    """Binary messages are JPEG frames. Text messages are JSON readings."""
    await ws.accept()
    with SessionLocal() as db:
        known = db.get(Feed, feed_id) is not None
    if not known:
        await ws.close(code=4401)
        return
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes"):
                try:
                    hub.push_frame(feed_id, message["bytes"])
                except ValueError as exc:
                    await ws.send_json({"error": str(exc)})
            elif message.get("text"):
                await _ingest_json(ws, feed_id, message["text"])
    except WebSocketDisconnect:
        return


async def _ingest_json(ws: WebSocket, feed_id: str, text: str) -> None:
    try:
        event = json.loads(text)
        if event.get("type") == "reading":
            values = {str(k): float(v) for k, v in event["values"].items()}
            alerts = hub.push_readings(feed_id, values)
            await sockets.broadcast({"type": "sensor_reading", "feed_id": feed_id, "values": values, "alerts": alerts})
    except (KeyError, TypeError, ValueError) as exc:
        await ws.send_json({"error": f"bad message: {exc}"})


@app.websocket("/ws/shopfloor")
async def shopfloor(ws: WebSocket) -> None:
    await ws.accept()
    sockets.clients.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        sockets.clients.discard(ws)


@app.post("/api/inspect/upload")
async def inspect_upload(image: Annotated[UploadFile, File()], serial: Annotated[str, Form()] = "") -> dict:
    data = await image.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "image too large")
    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if decoded is None:
        raise HTTPException(422, "not an image")
    try:
        result = await asyncio.to_thread(ins.sample_inspector().inspect, decoded)
    except RuntimeError as exc:
        raise _inspect_error(exc) from exc
    return await _finish(serial or f"UPLOAD-{int(time.time())}", "upload", result)
