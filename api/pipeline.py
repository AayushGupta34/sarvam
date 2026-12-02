"""Bridges the inspection pipeline into the API: sample boards and persistence."""
from __future__ import annotations

import json

import cv2
import numpy as np
from sqlalchemy import func, select

from inspection.bom import BomMapper
from inspection.inspector import BoardContext, Inspector
from inspection.schemas import InspectionResult

from .db import Board, DefectLog, Inspection, SessionLocal
from .settings import settings

SAMPLES = settings.data_dir / "sample_pcbs"
_inspector: Inspector | None = None


def sample_inspector() -> Inspector:
    global _inspector
    if _inspector is None:
        _inspector = Inspector(BoardContext.load(SAMPLES))
    return _inspector


def live_inspector(golden: np.ndarray) -> Inspector:
    """Inspector for a captured golden frame. With no BOM, regions are reported by position only."""
    mapper = BomMapper([], [], px_per_mm=1.0)
    return Inspector(BoardContext(golden, mapper, ""), sample_inspector().yolo)


def list_cases() -> list[dict]:
    cases = []
    for path in sorted(SAMPLES.glob("case_*/truth.json")):
        truth = json.loads(path.read_text(encoding="utf-8"))
        cases.append({"id": truth["id"], "title": truth["title"], "serial": truth["serial"]})
    return cases


def load_case(case_id: str) -> tuple[np.ndarray, np.ndarray, str]:
    folder = (SAMPLES / case_id).resolve()
    if not folder.is_relative_to(SAMPLES.resolve()) or not (folder / "truth.json").exists():
        raise FileNotFoundError(case_id)
    truth = json.loads((folder / "truth.json").read_text(encoding="utf-8"))
    return cv2.imread(str(folder / "test.jpg")), cv2.imread(str(folder / "xray.png"), cv2.IMREAD_GRAYSCALE), truth["serial"]


def recurrence_counts() -> dict[str, int]:
    with SessionLocal() as db:
        rows = db.execute(select(DefectLog.designator, func.count()).group_by(DefectLog.designator)).all()
    return {ref: count for ref, count in rows if ref}


def save(serial: str, source: str, result: InspectionResult) -> int:
    with SessionLocal() as db:
        if db.get(Board, serial) is None:
            db.add(Board(serial=serial))
            db.flush()
        row = Inspection(serial=serial, source=source, verdict=result.verdict, result=result.model_dump(mode="json"))
        row.defects = [DefectLog(defect_class=d.defect_class, designator=d.bom.designator if d.bom else None, score=d.score)
                       for d in result.defects]
        db.add(row)
        db.commit()
        return row.id

