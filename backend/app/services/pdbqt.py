from dataclasses import dataclass
import math
from pathlib import Path


ATOM_TAGS = {"ATOM", "HETATM"}
RECEPTOR_FORBIDDEN_TAGS = {"ROOT", "ENDROOT", "BRANCH", "ENDBRANCH", "TORSDOF"}
LIGAND_REQUIRED_TAGS = {"ROOT", "ENDROOT", "TORSDOF"}


class PDBQTValidationError(ValueError):
    pass


@dataclass(frozen=True)
class PDBQTRecord:
    line_number: int
    tag: str
    line: str


def validate_receptor_pdbqt(path: Path) -> None:
    records = _read_records(path)
    _require_atoms(path, records)
    _require_valid_coordinates(path, records)

    for record in records:
        if record.tag in RECEPTOR_FORBIDDEN_TAGS:
            raise PDBQTValidationError(
                f"Rigid receptor PDBQT contains ligand/flexible tag "
                f"{record.tag} at line {record.line_number}: {path}"
            )


def validate_ligand_pdbqt(path: Path) -> None:
    records = _read_records(path)
    _validate_ligand_records(path, records)


def validate_ligand_pdbqt_text(text: str, *, maximum_characters: int = 250_000) -> None:
    """Validate prepared ligand syntax from bounded text without writing a temp file."""
    if not isinstance(text, str) or not text.strip() or len(text) > maximum_characters:
        raise PDBQTValidationError("Ligand PDBQT text is empty or exceeds the input limit.")
    source = Path("<submitted PDBQT>")
    records = _parse_records(text, source)
    _validate_ligand_records(source, records)


def _validate_ligand_records(path: Path, records: list[PDBQTRecord]) -> None:
    _require_atoms(path, records)
    _require_valid_coordinates(path, records, require_spread=True)

    tags = {record.tag for record in records}
    missing = sorted(LIGAND_REQUIRED_TAGS - tags)
    if missing:
        raise PDBQTValidationError(
            f"Ligand PDBQT is missing required tag(s) {', '.join(missing)}: {path}"
        )

    torsdof = next(record for record in records if record.tag == "TORSDOF")
    parts = torsdof.line.split()
    if len(parts) != 2:
        raise PDBQTValidationError(
            f"Ligand PDBQT has invalid TORSDOF at line {torsdof.line_number}: {path}"
        )

    try:
        torsion_count = int(parts[1])
    except ValueError as exc:
        raise PDBQTValidationError(
            f"Ligand PDBQT has invalid TORSDOF at line {torsdof.line_number}: {path}"
        ) from exc

    if torsion_count < 0:
        raise PDBQTValidationError(
            f"Ligand PDBQT has negative TORSDOF at line {torsdof.line_number}: {path}"
        )


def _read_records(path: Path) -> list[PDBQTRecord]:
    if not path.is_file():
        raise PDBQTValidationError(f"PDBQT file does not exist: {path}")

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise PDBQTValidationError(f"PDBQT file is not valid UTF-8 text: {path}") from exc

    return _parse_records("\n".join(lines), path)


def _parse_records(text: str, source: Path) -> list[PDBQTRecord]:
    records: list[PDBQTRecord] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        tag = stripped.split(maxsplit=1)[0].upper()
        records.append(PDBQTRecord(line_number=line_number, tag=tag, line=line))

    return records


def _require_atoms(path: Path, records: list[PDBQTRecord]) -> None:
    if not any(record.tag in ATOM_TAGS for record in records):
        raise PDBQTValidationError(f"PDBQT contains no ATOM or HETATM records: {path}")


def _require_valid_coordinates(
    path: Path,
    records: list[PDBQTRecord],
    *,
    require_spread: bool = False,
) -> None:
    coordinates: list[tuple[float, float, float]] = []
    for record in records:
        if record.tag not in ATOM_TAGS:
            continue
        try:
            # PDB/PDBQT specifies x, y, z in fixed columns 31–54. Preserve the
            # original row so this works with and without an optional chain ID.
            point = tuple(
                float(record.line[start:end])
                for start, end in ((30, 38), (38, 46), (46, 54))
            )
        except ValueError:
            # Retain support for short, whitespace-delimited records used by
            # some converters and hand-authored inputs.
            parts = record.line.split()
            point = None
            for start in (5, 6):
                try:
                    candidate = tuple(float(value) for value in parts[start : start + 3])
                except (IndexError, ValueError):
                    continue
                if len(candidate) == 3:
                    point = candidate
                    break
            if point is None:
                raise PDBQTValidationError(
                    f"PDBQT has invalid atom coordinates at line {record.line_number}: {path}"
                )
        if len(point) != 3:
            raise PDBQTValidationError(
                f"PDBQT has invalid atom coordinates at line {record.line_number}: {path}"
            )
        if not all(math.isfinite(value) for value in point):
            raise PDBQTValidationError(
                f"PDBQT has non-finite atom coordinates at line {record.line_number}: {path}"
            )
        coordinates.append(point)

    if require_spread and len(coordinates) > 1:
        extents = [max(point[axis] for point in coordinates) - min(point[axis] for point in coordinates) for axis in range(3)]
        if max(extents) < 0.01:
            raise PDBQTValidationError(
                f"Ligand PDBQT atom coordinates have no spatial spread: {path}"
            )
