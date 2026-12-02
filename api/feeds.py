"""Live feeds. Any number run at once, and each is one of:

browser_camera  The operator's browser sends webcam frames over /ws/ingest/{id}.
edge_camera     tools/agent.py sends USB or RTSP camera frames over the same socket.
sensor          The browser or agent sends JSON readings. Limits are checked here in code.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Literal

import cv2
import numpy as np

FeedKind = Literal["browser_camera", "edge_camera", "sensor"]
FeedRole = Literal["aoi_top", "aoi_bottom", "xray", "thermal", "overview", "sensor"]
MAX_FRAME_BYTES = 8 * 1024 * 1024
STALE_AFTER_S = 5.0

# (min, max) per reading. None means no bound. Placeholder limits: replace with the real spec for each board type.
SENSOR_LIMITS: dict[str, tuple[float | None, float | None]] = {
    "rail_5v_v": (4.75, 5.25),
    "board_temp_c": (None, 65.0),
    "j3_contact_mohm": (None, 50.0),
}


def check_readings(values: dict[str, float]) -> list[dict]:
    out = []
    for name, value in values.items():
        if name in SENSOR_LIMITS:
            lo, hi = SENSOR_LIMITS[name]
            if (lo is not None and value < lo) or (hi is not None and value > hi):
                out.append({"reading": name, "value": value, "min": lo, "max": hi})
    return out


@dataclass
class FeedState:
    frame: bytes | None = None
    frame_at: float = 0.0
    frames: int = 0
    readings: dict[str, float] = field(default_factory=dict)
    reading_at: float = 0.0
    alerts: list[dict] = field(default_factory=list)
    golden: np.ndarray | None = None
    event: asyncio.Event = field(default_factory=asyncio.Event)

    def status(self) -> dict:
        last = max(self.frame_at, self.reading_at)
        return {"live": bool(last) and time.time() - last < STALE_AFTER_S, "last_seen": last or None, "frames": self.frames,
                "readings": self.readings, "alerts": self.alerts, "has_golden": self.golden is not None}


class FeedHub:
    def __init__(self) -> None:
        self.states: dict[str, FeedState] = {}

    def state(self, feed_id: str) -> FeedState:
        return self.states.setdefault(feed_id, FeedState())

    def push_frame(self, feed_id: str, jpeg: bytes) -> None:
        if len(jpeg) > MAX_FRAME_BYTES:
            raise ValueError("frame too large")
        if jpeg[:2] != b"\xff\xd8":
            raise ValueError("frames must be JPEG")
        state = self.state(feed_id)
        state.frame, state.frame_at = jpeg, time.time()
        state.frames += 1
        state.event.set()
        state.event = asyncio.Event()

    def push_readings(self, feed_id: str, values: dict[str, float]) -> list[dict]:
        state = self.state(feed_id)
        state.readings, state.reading_at = values, time.time()
        state.alerts = check_readings(values)
        return state.alerts

    def latest_image(self, feed_id: str) -> np.ndarray | None:
        state = self.state(feed_id)
        if state.frame is None:
            return None
        return cv2.imdecode(np.frombuffer(state.frame, np.uint8), cv2.IMREAD_COLOR)

    async def stream(self, feed_id: str):
        """Yield multipart MJPEG, which a plain <img> tag can display."""
        state = self.state(feed_id)
        while True:
            if state.frame:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + state.frame + b"\r\n"
            try:
                await asyncio.wait_for(state.event.wait(), timeout=10)
            except asyncio.TimeoutError:
                continue


hub = FeedHub()
