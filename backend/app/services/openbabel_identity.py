"""Bounded structure identity calculation using the installed Open Babel CLI.

This intentionally exposes only fields verified from the selected output
format. It is not a substitute for RDKit descriptors or conformer generation.
"""

from functools import lru_cache
import math
import re

from app.services.converter import _run_obabel

MAX_SMILES_LENGTH = 4000
INCHIKEY_PATTERN = re.compile(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")


class OpenBabelIdentityError(Exception):
    def __init__(self, message: str, *, unavailable: bool = False):
        super().__init__(message)
        self.unavailable = unavailable


@lru_cache(maxsize=1)
def _version() -> str:
    try:
        result = _run_obabel(["-V"], timeout_seconds=5)
    except (OSError, RuntimeError):
        raise OpenBabelIdentityError("Open Babel could not be started.", unavailable=True) from None
    banner = ((result.stdout or "") + " " + (result.stderr or "")).strip()
    if result.returncode != 0 or not banner.startswith("Open Babel"):
        raise OpenBabelIdentityError("Open Babel version could not be verified.", unavailable=True)
    return banner[:120]


def analyze_smiles_identity(smiles: str) -> dict:
    """Canonicalize and identify one bounded SMILES with Open Babel."""
    if not isinstance(smiles, str) or not smiles.strip():
        raise ValueError("SMILES is required.")
    value = smiles.strip()
    if len(value) > MAX_SMILES_LENGTH:
        raise ValueError(f"SMILES exceeds the {MAX_SMILES_LENGTH}-character limit.")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError("SMILES must not contain control characters or line breaks.")

    version = _version()
    line = f"{value}\tMoliDockInput\n"
    try:
        result = _run_obabel(
            ["-ismi", "-ocan", "--append", "formula MW InChIKey", "-"],
            input_text=line,
            timeout_seconds=10,
        )
    except (OSError, RuntimeError):
        raise OpenBabelIdentityError("Open Babel identity calculation failed to start or timed out.", unavailable=True) from None

    if result.returncode != 0:
        raise ValueError("Open Babel did not parse the supplied SMILES as a molecule.")
    records = [item.strip() for item in (result.stdout or "").splitlines() if item.strip()]
    if len(records) != 1 or "\t" not in records[0]:
        raise ValueError("Open Babel did not return exactly one molecular identity record.")
    canonical_smiles, metadata = records[0].split("\t", 1)
    fields = metadata.split()
    if len(fields) != 4 or fields[0] != "MoliDockInput":
        raise ValueError("Open Babel returned an incomplete molecular identity record.")
    formula, mass_text, inchikey = fields[1:]
    try:
        molecular_weight = float(mass_text)
    except ValueError:
        raise ValueError("Open Babel returned an invalid molecular weight.") from None
    if not canonical_smiles or not formula or not math.isfinite(molecular_weight) or molecular_weight <= 0:
        raise ValueError("Open Babel returned invalid structure identity fields.")
    if not INCHIKEY_PATTERN.fullmatch(inchikey):
        raise ValueError("Open Babel did not return a valid InChIKey.")

    stderr = (result.stderr or "").casefold()
    warnings = []
    if "superatom.txt" in stderr:
        warnings.append("The installation is missing optional superatom alias data; use ordinary explicit SMILES tokens.")
    if "could not find contribution data file" in stderr:
        warnings.append("Some optional descriptor contribution data are unavailable and were not calculated.")
    return {
        "input_smiles": value,
        "canonical_smiles": canonical_smiles,
        "formula": formula,
        "molecular_weight_g_mol": round(molecular_weight, 4),
        "inchikey": inchikey,
        "method": {
            "software": version,
            "operation": "Open Babel canonical SMILES, molecular formula, average molecular mass and InChIKey",
            "limitations": "This identity operation does not calculate logP, TPSA, fingerprints, stereochemical confidence, ADMET, biological activity, or conformers. Canonicalization follows the installed Open Babel build; verify identity and charge state for research use.",
            "warnings": warnings,
        },
    }
