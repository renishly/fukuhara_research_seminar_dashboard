"""Export, and then remove, what v2 no longer uses: the old tables about the
agents themselves (skills, skill trees, activity logs, check-ins...) and the
files only they had.

v2 copies what it needs by itself and leaves the old tables alone, so there is
no hurry. Once everyone is happy with v2 (from the app folder, with the site's
settings in .env):

    python scripts/remove_old_tables.py export old-dashboard.zip
        Saves every old table (as JSON) and its files into one zip. Changes nothing.
        The agents' keys are left out.

    python scripts/remove_old_tables.py remove old-dashboard.zip
        Checks that the zip holds everything that's there, asks you to type
        REMOVE, and only then deletes it. This can't be undone, and after it
        the site can't be put back to the version before v2.
"""

import json
import sys
import zipfile
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import MetaData, Table, inspect, select as sql_select, text  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

import storage  # noqa: E402
from db import AgentMonitor, Attachment, SiteNote, StoredFile, Submission, Task, engine  # noqa: E402
from move_from_v1 import NOTE, OLD_TABLES  # noqa: E402
from uploads import delete_stored_file  # noqa: E402


def as_json(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def old_rows(db: Session) -> dict[str, list[dict]]:
    """Every old table that's there, with its rows (without agents' keys)."""
    there = set(inspect(db.connection()).get_table_names())
    found = {}
    for name in OLD_TABLES:
        if name in there:
            table = Table(name, MetaData(), autoload_with=db.connection(), resolve_fks=False)
            found[name] = [{key: value for key, value in row._mapping.items() if "api_key" not in key}
                           for row in db.connection().execute(sql_select(table))]
    return found


def old_files(db: Session, tables: dict[str, list[dict]]) -> list[StoredFile]:
    """The files that only the old tables use."""
    theirs = {value for rows in tables.values() for row in rows for key, value in row.items()
              if key.endswith("file_id") and value is not None}
    used = set()
    for column in (Attachment.file_id, AgentMonitor.file_id, Task.file_id, Submission.file_id):
        used |= set(db.exec(select(column).where(column.is_not(None))).all())
    return [stored for number in sorted(theirs - used) if (stored := db.get(StoredFile, number))]


def name_in_zip(stored: StoredFile) -> str:
    return f"files/{stored.id}-{stored.filename.replace('/', '_')}"


def export(db: Session, path: Path) -> str:
    if path.exists():
        return f"{path} is already there. Choose another name."
    tables = old_rows(db)
    files, missing = old_files(db, tables), []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, rows in tables.items():
            archive.writestr(f"tables/{name}.json", json.dumps(rows, ensure_ascii=False, indent=1, default=as_json))
        for stored in files:
            try:
                archive.writestr(name_in_zip(stored), storage.read_all(stored.storage_path))
            except storage.StorageError:
                missing.append(stored.filename)
    done = f"Saved {sum(map(len, tables.values()))} rows of {len(tables)} tables and {len(files) - len(missing)} files in {path}."
    return done + (f" Not found in the file storage: {', '.join(missing)}." if missing else "")


def problem_with(db: Session, path: Path, tables: dict[str, list[dict]]) -> str | None:
    """Why the old tables can't be removed yet, or None."""
    if db.get(SiteNote, NOTE) is None:
        return "The data hasn't been moved to v2 yet: start v2 once first."
    if not path.is_file():
        return f"There is no {path}. Export first."
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        for name, rows in tables.items():
            saved = json.loads(archive.read(f"tables/{name}.json")) if f"tables/{name}.json" in names else []
            if saved != json.loads(json.dumps(rows, default=as_json)):
                return f"{path} doesn't hold everything in the table {name}. Export again."
        lost = [s.filename for s in old_files(db, tables) if name_in_zip(s) not in names]
        if lost:
            return f"{path} doesn't hold these files: {', '.join(lost)}."
    return None


def remove(db: Session, tables: dict[str, list[dict]]) -> str:
    files = old_files(db, tables)
    postgres = db.connection().dialect.name == "postgresql"
    for name in tables:
        db.connection().execute(text(f'DROP TABLE "{name}"' + (" CASCADE" if postgres else "")))
    for stored in files:
        delete_stored_file(db, stored.id)
    db.commit()
    return f"Removed {len(tables)} old tables and {len(files)} files."


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("export", "remove"):
        sys.exit(__doc__)
    path = Path(sys.argv[2])
    with Session(engine) as db:
        if sys.argv[1] == "export":
            print(export(db, path))
            return
        tables = old_rows(db)
        if not tables:
            sys.exit("There are no old tables.")
        if problem := problem_with(db, path, tables):
            sys.exit(problem)
        print(f"This deletes {len(tables)} old tables and {len(old_files(db, tables))} files for good:")
        print("  " + ", ".join(f"{name} ({len(rows)})" for name, rows in tables.items()))
        if input("Type REMOVE to go on: ").strip() != "REMOVE":
            sys.exit("Nothing was removed.")
        print(remove(db, tables))


if __name__ == "__main__":
    main()
