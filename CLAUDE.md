# EMS Inspection

Post-assembly PCB inspection for tier 2-3 EMS factories. Part of Aayush's IDEAS (IIT Bombay pre-incubation) venture work. See README.md for layout and run steps.

## Design decisions

- Pass/fail and defect class are decided in code. The root-cause step is a rule table in `inspection/root_cause.py`; an optional model call may only re-rank its candidates and falls back to the rules on any bad reply.
- No external AI APIs are used. Keep it that way unless Aayush asks.
- Sensor limits (`SENSOR_LIMITS` in `api/feeds.py`) and the 25% BGA void limit are placeholders.

## Known issues

- On the committed samples, case_01 reports extra unclassified anomalies at the right board edge, and the regenerated case_05 in `tests/test_inspection.py` does the same. Likely illumination or registration edge effects. Lighting and radiometry fixes were made in a local session but never committed.

## Working notes

- Aayush wants minimal, scoped edits, direct technical answers, and docs that do not read as AI-generated.
- Run tests from the repo root: `python -m pytest`.
