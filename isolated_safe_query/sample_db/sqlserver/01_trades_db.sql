-- Sample trading database for Safe Query. ALL DATA IS MADE UP.
-- Run by the one-time setup container with the admin login.
-- Re-running it rebuilds the sample database from scratch.
SET NOCOUNT ON;
GO
IF DB_ID('TradesDB') IS NOT NULL
BEGIN
    ALTER DATABASE TradesDB SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
    DROP DATABASE TradesDB;
END
GO
CREATE DATABASE TradesDB;
GO
USE TradesDB;
GO

CREATE TABLE dbo.DESKS (
    desk_code  CHAR(2)      NOT NULL PRIMARY KEY,
    desk_name  VARCHAR(50)  NOT NULL
);

CREATE TABLE dbo.CLIENTS (
    client_id    INT          NOT NULL PRIMARY KEY,
    client_name  VARCHAR(100) NOT NULL,
    email        VARCHAR(120) NULL,
    phone        VARCHAR(30)  NULL,
    country_code CHAR(2)      NOT NULL,
    segment      VARCHAR(20)  NOT NULL
);

CREATE TABLE dbo.TRADES (
    trade_id    INT           NOT NULL PRIMARY KEY,
    client_id   INT           NOT NULL REFERENCES dbo.CLIENTS(client_id),
    desk_code   CHAR(2)       NOT NULL REFERENCES dbo.DESKS(desk_code),
    trade_date  DATE          NOT NULL,
    instrument  VARCHAR(20)   NOT NULL,
    quantity    INT           NOT NULL,
    price       DECIMAL(12,2) NOT NULL,
    status      VARCHAR(10)   NOT NULL,   -- DONE or CANCELLED
    notes       VARCHAR(200)  NULL
);
GO

INSERT INTO dbo.DESKS (desk_code, desk_name) VALUES
 ('EQ', 'Equities'), ('FX', 'Foreign exchange'), ('FI', 'Fixed income'), ('CM', 'Commodities');

-- 60 made-up clients, built from made-up first and last names.
;WITH firsts AS (
    SELECT v.n, v.name FROM (VALUES
     (0,'Alma'),(1,'Bram'),(2,'Cora'),(3,'Dirk'),(4,'Elin'),(5,'Finn'),
     (6,'Greta'),(7,'Hugo'),(8,'Ines'),(9,'Joris'),(10,'Kaia'),(11,'Lasse')) v(n, name)
), lasts AS (
    SELECT v.n, v.name FROM (VALUES
     (0,'Vandermolen'),(1,'Okafor'),(2,'Lindqvist'),(3,'Moreau'),(4,'Tanaka')) v(n, name)
)
INSERT INTO dbo.CLIENTS (client_id, client_name, email, phone, country_code, segment)
SELECT
    f.n * 5 + l.n + 1,
    f.name + ' ' + l.name,
    LOWER(f.name) + '.' + LOWER(l.name) + '@example.com',
    '+31 6 ' + RIGHT('0000' + CAST(1000 + (f.n * 5 + l.n) * 37 AS VARCHAR(4)), 4) + ' ' + RIGHT('0000' + CAST(2000 + (f.n * 5 + l.n) * 53 AS VARCHAR(4)), 4),
    CASE (f.n + l.n) % 4 WHEN 0 THEN 'NL' WHEN 1 THEN 'GB' WHEN 2 THEN 'DE' ELSE 'FR' END,
    CASE (f.n * 5 + l.n) % 3 WHEN 0 THEN 'RETAIL' WHEN 1 THEN 'CORPORATE' ELSE 'INSTITUTIONAL' END
FROM firsts f CROSS JOIN lasts l;

-- 20,000 made-up trades across 2024 and 2025.
;WITH nums AS (
    SELECT TOP (20000) ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) AS n
    FROM sys.all_objects a CROSS JOIN sys.all_objects b
)
INSERT INTO dbo.TRADES (trade_id, client_id, desk_code, trade_date, instrument, quantity, price, status, notes)
SELECT
    n,
    (n * 7919) % 60 + 1,
    CASE n % 4 WHEN 0 THEN 'EQ' WHEN 1 THEN 'FX' WHEN 2 THEN 'FI' ELSE 'CM' END,
    DATEADD(DAY, (n * 37) % 731, CAST('2024-01-01' AS DATE)),
    CASE n % 5 WHEN 0 THEN 'AAPL' WHEN 1 THEN 'EURUSD' WHEN 2 THEN 'NL10Y' WHEN 3 THEN 'BRENT' ELSE 'ASML' END,
    (n * 13) % 1000 + 1,
    CAST(((n * 31) % 50000) / 100.0 + 1 AS DECIMAL(12,2)),
    CASE WHEN n % 17 = 0 THEN 'CANCELLED' ELSE 'DONE' END,
    CASE WHEN n % 997 = 0 THEN 'client asked to call back on +31 6 5550 1234'
         WHEN n % 1499 = 0 THEN 'send the confirmation to lasse.tanaka@example.com'
         WHEN n % 250 = 0 THEN 'checked by desk' ELSE NULL END
FROM nums;
GO
