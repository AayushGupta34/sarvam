"""Edge agent. Runs next to the camera or test fixture and pushes frames and readings
to the API over a WebSocket, so no inbound ports need opening on the factory side.

Examples (from the repo root):
  python tools/agent.py --server ws://localhost:8000 --feed <id> --camera rtsp://10.0.0.5/stream
  python tools/agent.py --server ws://localhost:8000 --feed <id> --camera folder:data/sample_pcbs
  python tools/agent.py --server ws://localhost:8000 --feed <id> --camera 0
  python tools/agent.py --server ws://localhost:8000 --feed <id> --sensor simulated
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from pathlib import Path

import cv2
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from inspection.camera import Camera, FolderCamera, OpenCvCamera  # noqa: E402


def open_camera(spec: str) -> Camera:
    if spec.startswith("folder:"):
        return FolderCamera(Path(spec[7:]))
    return OpenCvCamera(int(spec) if spec.isdigit() else spec)


def read_sensors(spec: str) -> dict[str, float]:
    if spec == "simulated":
        return {"rail_5v_v": round(random.gauss(5.0, 0.12), 3), "board_temp_c": round(random.gauss(52, 7), 1),
                "j3_contact_mohm": round(random.gauss(28, 12), 1)}
    # serial:COM3:115200 expects one JSON object per line from the fixture.
    import serial

    _, port, baud = spec.split(":")
    with serial.Serial(port, int(baud), timeout=2) as link:
        return {k: float(v) for k, v in json.loads(link.readline()).items()}


async def run(args: argparse.Namespace) -> None:
    url = f"{args.server.rstrip('/')}/ws/ingest/{args.feed}"
    camera = open_camera(args.camera) if args.camera else None
    period = 1 / args.fps
    while True:
        try:
            async with websockets.connect(url, max_size=None) as ws:
                print("connected")
                while True:
                    started = time.monotonic()
                    if camera:
                        frame = await asyncio.to_thread(camera.grab)
                        if frame is not None:
                            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, args.quality])
                            if ok:
                                await ws.send(jpeg.tobytes())
                    if args.sensor:
                        values = await asyncio.to_thread(read_sensors, args.sensor)
                        await ws.send(json.dumps({"type": "reading", "values": values}))
                    await asyncio.sleep(max(0.0, period - (time.monotonic() - started)))
        except (OSError, websockets.ConnectionClosed) as exc:
            print(f"disconnected ({exc}), retrying in 3 s")
            await asyncio.sleep(3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True)
    parser.add_argument("--feed", required=True)
    parser.add_argument("--camera", help="device index, rtsp:// URL or folder:<path>")
    parser.add_argument("--sensor", help="simulated or serial:<port>:<baud>")
    parser.add_argument("--fps", type=float, default=5)
    parser.add_argument("--quality", type=int, default=85)
    asyncio.run(run(parser.parse_args()))
