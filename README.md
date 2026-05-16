# SalesMate

SalesMate is an AI-assisted sales workbench prototype for daily planning, client intelligence, sales notes, local calendar/reminder integration, opportunity pipeline review, and roleplay coaching.

## Current Prototype

- `index.html` contains the single-page interface.
- `server.py` contains the FastAPI backend and integrations for DeepSeek, IMA notes, macOS Calendar, and Reminders.
- `test_report.md` records the current calendar/reminder diagnostics.

## Run Locally

```bash
python3 server.py
```

Then open:

```text
http://localhost:8766
```

DeepSeek and IMA features depend on local credentials configured outside this repository.
