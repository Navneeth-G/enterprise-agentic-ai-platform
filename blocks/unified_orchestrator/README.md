# Block 7: Enterprise Unified Orchestrator & "One Place to Go" Portal

Connects **all 6 independent DataPlatform blocks over HTTP JSON only** (zero cross-block Python imports) into a single chat window, **"Waiting for You"** human approval inbox, live health grid, and Manager **Global Kill Switch**.

- **Default Host Port:** `8100` (Web UI: `http://localhost:8100`)
- **Run Standalone:** `docker build -t unified-orchestrator . && docker run -p 8100:8080 unified-orchestrator`
- **Run Tests:** `pytest -v`
