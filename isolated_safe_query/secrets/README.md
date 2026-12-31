# Local secrets (made up)

These files hold **made-up** passwords for the **made-up** sample databases on this PC.
They are never shared and never copied into an image (see `.dockerignore`).
At work, Safe Query fetches passwords from the company's secret store instead, or uses a cloud identity with no password at all.

| File | Used by |
| --- | --- |
| `sqlserver-admin.env` | The sample SQL Server, its setup, and the tests |
| `safe-query.env` | Safe Query's own logins: read-only to the sample database, and to its own database (stand-in for the secret store) |
| `safe-query-db-admin.env` | Safe Query's own PostgreSQL and its one-time setup |
| `sign-in.env` | The stand-in sign-in service (Keycloak): made-up people, agents and their secrets. Stands in for Microsoft Entra ID. |
| `langfuse.env` | Langfuse and the containers it needs (AI agent records and test scores) |
| `oracle-admin.env` | The sample Oracle database and its one-time setup |
| `dashboard.env` | The control dashboard's client secret at the stand-in sign-in; read by the sign-in and the dashboard |
| `dashboard-session.env` | The key that signs the dashboard's session cookie; the dashboard only |
| `backup-space.env` | Where Safe Query keeps part 2 backups (the local Azurite copy); the safe-query service and the tests only, never the dashboard |

The `.example` files show the shape. Copy one to the name without `.example` to start fresh.
