\getenv platform_password PLATFORM_DB_PASSWORD

CREATE ROLE platform_app LOGIN PASSWORD :'platform_password';
CREATE DATABASE platform OWNER platform_app;
CREATE DATABASE warehouse;
REVOKE CONNECT ON DATABASE warehouse FROM PUBLIC;
