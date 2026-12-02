from __future__ import annotations

import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import feeds
from api.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_api_inspect_flow_and_persistence(client):
    cases = client.get("/api/cases").json()
    assert len(cases) == 6
    with client.websocket_connect("/ws/shopfloor") as ws:
        body = client.post("/api/inspect", json={"case_id": "case_02_tombstone_c14"}).json()
        assert ws.receive_json()["type"] == "inspection"
    assert body["verdict"] == "FAIL" and body["defects"][0]["bom"]["designator"] == "C14"
    assert body["diagnoses"][0]["hypotheses"][0]["fault"] == "Reflow Thermal Zone Ramp Rate"
    assert client.get("/api/inspections").json()[0]["serial"] == body["serial"]
    assert client.post("/api/inspect", json={"case_id": "../../secrets"}).status_code == 404


def _jpeg(fill: int = 90) -> bytes:
    rng = np.random.default_rng(5)
    image = rng.integers(0, 255, (300, 400, 3), np.uint8)
    image = cv2.GaussianBlur(image, (5, 5), 0)
    image[:40, :40] = fill
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


def test_many_feeds_run_at_once(client):
    ids = [client.post("/api/feeds", json={"name": f"cam {i}", "kind": "browser_camera"}).json()["id"] for i in range(4)]
    sensor = client.post("/api/feeds", json={"name": "fixture", "kind": "sensor", "role": "sensor"}).json()["id"]
    sockets = [client.websocket_connect(f"/ws/ingest/{i}") for i in ids]
    for ws in sockets:
        ws.__enter__().send_bytes(_jpeg())
    with client.websocket_connect(f"/ws/ingest/{sensor}") as ws:
        ws.send_text(json.dumps({"type": "reading", "values": {"rail_5v_v": 4.5, "board_temp_c": 40}}))
        ws.send_text("not json")
        assert "bad message" in ws.receive_json()["error"]
    for ws in sockets:
        ws.__exit__(None, None, None)
    feeds_now = {f["id"]: f for f in client.get("/api/feeds").json()}
    assert all(feeds_now[i]["live"] and feeds_now[i]["frames"] == 1 for i in ids)
    assert feeds_now[sensor]["alerts"] == [{"reading": "rail_5v_v", "value": 4.5, "min": 4.75, "max": 5.25}]
    assert client.get(f"/api/feeds/{ids[0]}/latest.jpg").content[:2] == b"\xff\xd8"


def test_live_feed_golden_then_inspect(client):
    feed = client.post("/api/feeds", json={"name": "bench", "kind": "browser_camera"}).json()["id"]
    assert client.post(f"/api/feeds/{feed}/inspect", json={}).status_code == 409
    with client.websocket_connect(f"/ws/ingest/{feed}") as ws:
        ws.send_bytes(_jpeg())
        ws.send_text(json.dumps({"type": "reading", "values": {}}))
    assert client.post(f"/api/feeds/{feed}/golden").status_code == 200
    assert client.post(f"/api/feeds/{feed}/inspect", json={"serial": "B-1"}).json()["verdict"] == "PASS"


def test_ingest_rejects_unknown_feed_and_non_jpeg(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/ingest/nope") as ws:
            ws.receive_text()
    with pytest.raises(ValueError):
        feeds.hub.push_frame("x", b"not a jpeg")
