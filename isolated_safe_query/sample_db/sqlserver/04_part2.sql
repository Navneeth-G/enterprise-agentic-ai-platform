-- Part 2 (milestones 11 to 14): a made-up table that agents may change, and a login that may change it.
-- The trades themselves are never changed, so the part 1 tests keep their numbers.
--
--   sq_changer : Safe Query's "change rows" login. Reads, and adds, changes and deletes rows
--                of dbo.DESK_TARGETS only. It can't change tables (no "change structure" login).
SET NOCOUNT ON;
GO
USE TradesDB;
GO
CREATE TABLE dbo.DESK_TARGETS (
    desk_code     CHAR(2)      NOT NULL REFERENCES dbo.DESKS (desk_code),
    target_year   INT          NOT NULL,
    target_trades INT          NOT NULL,
    note          VARCHAR(200) NULL,
    PRIMARY KEY (desk_code, target_year)
);
INSERT INTO dbo.DESK_TARGETS (desk_code, target_year, target_trades, note) VALUES
 ('EQ', 2025, 2600, 'agreed in January'), ('FX', 2025, 2500, NULL), ('FI', 2025, 2400, NULL), ('CM', 2025, 2450, NULL),
 ('EQ', 2026, 2800, NULL), ('FX', 2026, 2700, 'ask Greta Moreau about this'), ('FI', 2026, 2500, NULL),
 ('CM', 2026, 2600, NULL);
GO
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'sq_changer')
    DROP LOGIN sq_changer;
GO
CREATE LOGIN sq_changer WITH PASSWORD = '$(SQ_CHANGER_PASSWORD)', CHECK_POLICY = ON, DEFAULT_DATABASE = TradesDB;
GO
USE TradesDB;
GO
CREATE USER sq_changer FOR LOGIN sq_changer;
ALTER ROLE db_datareader ADD MEMBER sq_changer;
GRANT SHOWPLAN TO sq_changer;
GRANT INSERT, UPDATE, DELETE ON dbo.DESK_TARGETS TO sq_changer;
GO
