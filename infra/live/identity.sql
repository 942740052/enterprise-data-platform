\getenv identity_password IDENTITY_PASSWORD
CREATE ROLE identity_app LOGIN PASSWORD :'identity_password';
CREATE DATABASE identity_store OWNER identity_app;
REVOKE CONNECT ON DATABASE identity_store FROM PUBLIC;
GRANT CONNECT ON DATABASE identity_store TO identity_app;
REVOKE CONNECT ON DATABASE platform FROM PUBLIC;
GRANT CONNECT ON DATABASE platform TO platform_app;
