-- Logins for the sample database. The passwords are MADE UP and come from
-- the local file secrets/local.env (sqlcmd reads them as $(NAME) variables).
--
-- One login per role, never one powerful login for everything:
--   sq_reader : Safe Query's read-only login (part 1). Reads data and nothing else.
SET NOCOUNT ON;
GO
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'sq_reader')
    DROP LOGIN sq_reader;
GO
CREATE LOGIN sq_reader WITH PASSWORD = '$(SQ_READER_PASSWORD)',
    CHECK_POLICY = ON, DEFAULT_DATABASE = TradesDB;
GO
USE TradesDB;
GO
CREATE USER sq_reader FOR LOGIN sq_reader;
ALTER ROLE db_datareader ADD MEMBER sq_reader;
GO
-- Guardrail 10 uses the database's own estimate. SHOWPLAN lets the login see a
-- query plan without running the query. It can't change anything.
GRANT SHOWPLAN TO sq_reader;
GO
