"""Entrypoint for fixed, JSON-serialized, isolated scientific operations."""

from __future__ import annotations

import json
import sys

from fastapi import HTTPException


def main() -> int:
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict) or not isinstance(request.get("payload"), dict):
            raise ValueError("Worker request must be a JSON object with a payload.")
        payload = request["payload"]
        operation = request.get("operation")
        if operation == "mm_minimize":
            from app.services.molecular_design import _minimize_molecule_local

            result = _minimize_molecule_local(
                payload["smiles"],
                force_field_name=payload["force_field_name"],
                seed=payload["seed"],
                max_iterations=payload["max_iterations"],
                budget=payload["budget"],
            )
        elif operation == "qsar_fit":
            from app.services.qsar import _fit_qsar_payload

            result = _fit_qsar_payload(
                name=payload["name"], endpoint=payload["endpoint"], records=payload["records"],
                dataset_source=payload["dataset_source"], source_license=payload["source_license"],
                budget=payload["budget"],
            )
        else:
            raise ValueError("Worker operation is not allowlisted.")
        envelope = {"ok": True, "result": result}
    except HTTPException as exc:
        envelope = {"ok": False, "error": {"status_code": exc.status_code, "detail": str(exc.detail)}}
    except (KeyError, TypeError, ValueError) as exc:
        envelope = {"ok": False, "error": {"status_code": 422, "detail": str(exc)}}
    except Exception:
        envelope = {"ok": False, "error": {"status_code": 503, "detail": "Scientific worker calculation failed."}}
    try:
        sys.stdout.write(json.dumps(envelope, separators=(",", ":"), allow_nan=False))
        sys.stdout.flush()
        return 0
    except (TypeError, ValueError):
        sys.stdout.write('{"ok":false,"error":{"status_code":503,"detail":"Scientific worker returned non-finite output."}}')
        sys.stdout.flush()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
