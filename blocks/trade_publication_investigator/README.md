# Block 4: Trade & Account Publication Investigator (`Use Case 3.3`)

Standalone 7-step playbook agent: Resolve ID → Data Arrival → Workflow Status → Eligibility → Sign-Offs → PARTY_REF/INSTR_REF Reference Data → Publication Log.

- **Default Host Port:** `8102` (container `8080`)
- **Zero cross-block Python imports.** Optional HTTP call to Knowledge Base (`KNOWLEDGE_BASE_URL`).
- **Key Safeguards:** Grounding check, `"cause not determined"` abstention when evidence is missing, ServiceNow escalation draft requires human approval, SHA-256 JSONL evidence packs, RBAC, Kill Switch.
- **Run Standalone:** `docker build -t agentic-trade-pub . && docker run -p 8102:8080 agentic-trade-pub`
- **Run Tests:** `pytest -v`
