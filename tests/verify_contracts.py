"""Check local OpenAPI references and validate representative payloads.

Run python -m pip install PyYAML jsonschema followed by python tests/verify_contracts.py.
"""
from pathlib import Path
from urllib.parse import unquote

import yaml
from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[1] / "contracts"
DOCUMENTS = {path.name: yaml.safe_load(path.read_text(encoding="utf-8")) for path in ROOT.glob("*.yaml")}


def resolve(origin, ref):
    path, fragment = ref.split("#", 1)
    target = DOCUMENTS[path.removeprefix("./") or origin]
    for key in unquote(fragment).removeprefix("/").split("/"):
        target = target[key.replace("~1", "/").replace("~0", "~")]
    return target


def check_refs(origin, value):
    if isinstance(value, list):
        for item in value:
            check_refs(origin, item)
    if isinstance(value, dict):
        if "$ref" in value:
            resolve(origin, value["$ref"])
        for item in value.values():
            check_refs(origin, item)


def main():
    root = DOCUMENTS["openapi.yaml"]
    operations = set()
    for name, doc in DOCUMENTS.items():
        check_refs(name, doc)
        for schema in doc["components"]["schemas"].values():
            Draft202012Validator.check_schema(schema)
        for section in ("paths", "webhooks"):
            for path, item in doc.get(section, {}).items():
                if doc is not root:
                    ref = root[section][path]["$ref"]
                    if resolve("openapi.yaml", ref) is not item:
                        raise ValueError(f"Incorrect link to {name}: {path}")
                for method in ("get", "post", "put", "patch", "delete"):
                    if method not in item:
                        continue
                    operation = item[method]["operationId"]
                    if operation in operations:
                        raise ValueError(f"Duplicate operationId: {operation}")
                    operations.add(operation)

    # Validate referenced schemas in their original document context.
    intake = root["components"]["schemas"]
    job = intake["IntakeDirectory"]["properties"]["jobs"]["items"]["properties"]
    for schema, payload in [
        (intake["IntakeConnection"], {"id": 1, "profile": "csv-upload", "name": "库存", "enabled": False}),
        (job["mapping"], {"编号": "column_1", "数量": "column_2"}),
        (job["mapping"], {"sku": "product_id", "quantity": "units"}),
        (job["errorCode"], "CSV_INVALID"),
    ]:
        Draft202012Validator({"components": root["components"], **schema}).validate(payload)
    reports = DOCUMENTS["reports.yaml"]
    preview = reports["paths"]["/api/v1/reports/preview"]["post"]["requestBody"]["content"]["application/json"]
    Draft202012Validator({"components": reports["components"], **preview["schema"]}).validate(preview["example"])
    print(f"Verified {len(DOCUMENTS)} OpenAPI documents and {len(operations)} operations")


if __name__ == "__main__":
    main()
