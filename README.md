# SalesMate

SalesMate is an AI-assisted sales workbench prototype for daily planning, client intelligence, sales notes, local calendar/reminder integration, opportunity pipeline review, and roleplay coaching.

## Current Prototype

- `index.html` contains the single-page interface.
- `server.py` contains the FastAPI backend and integrations for DeepSeek, IMA notes, macOS Calendar, and Reminders.
- `test_report.md` records the current calendar/reminder diagnostics.

## V0.2 Direction

The first upgrade turns the prototype into a small sales loop:

1. Capture a sales note.
2. Extract clients, todos, and risks with AI.
3. Save the extraction into the local SalesMate workspace.
4. Review generated clients, opportunities, and follow-up tasks from the dashboard and Pipeline.
5. Open a Pipeline opportunity to edit the deal and review the linked client battlecard.
6. Review client assets in the client war room, with live workspace metrics feeding the dashboard, pipeline, and review views.
7. Add manual follow-up records and tasks from the opportunity battlecard.

Calendar and Reminders integrations now return structured status messages from `/api/integrations/status` and feature APIs, so the UI can degrade gracefully when macOS privacy permissions are missing.

Runtime workspace data is stored in `data/salesmate.json` and is intentionally ignored by Git.

## Run Locally

```bash
python3 server.py
```

Then open:

```text
http://localhost:8766
```

DeepSeek and IMA features depend on local credentials configured outside this repository.
