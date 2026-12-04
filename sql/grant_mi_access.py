import os
import struct
import uuid
import pyodbc

token = os.environ["SQL_ACCESS_TOKEN"]
principal_id = os.environ["FUNC_PRINCIPAL_ID"]
app_name = "nextplay-gamerec-func"

token_bytes = token.encode("utf-16-le")
token_struct = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)

conn = pyodbc.connect(
    "Driver={ODBC Driver 18 for SQL Server};"
    "Server=tcp:broadmoorweather.database.windows.net,1433;"
    "Database=gamerecommendations;Encrypt=yes;TrustServerCertificate=no;",
    attrs_before={1256: token_struct},
    autocommit=True,
)
cur = conn.cursor()

cur.execute("SELECT 1 FROM sys.database_principals WHERE name = ?", (app_name,))
if not cur.fetchone():
    try:
        cur.execute(f"CREATE USER [{app_name}] FROM EXTERNAL PROVIDER;")
        print("Created database user via FROM EXTERNAL PROVIDER")
    except pyodbc.Error:
        sid_hex = "0x" + uuid.UUID(principal_id).bytes_le.hex()
        cur.execute(f"CREATE USER [{app_name}] WITH SID = {sid_hex}, TYPE = E;")
        print("Created database user via Entra SID")

cur.execute(f"ALTER ROLE db_datareader ADD MEMBER [{app_name}];")
cur.execute(f"ALTER ROLE db_datawriter ADD MEMBER [{app_name}];")
print(f"Granted db_datareader and db_datawriter to {app_name}")
conn.close()
