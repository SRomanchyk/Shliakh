"""Запасний шлях до libpq на Windows.

psycopg спершу пробує власну скомпільовану бібліотеку (psycopg-binary). На Windows 11 захист
Smart App Control може заблокувати її файл («An Application Control policy has blocked this file»),
і тоді сервер не з'єднується з базою. psycopg уміє працювати й через libpq — бібліотеку з
установленого PostgreSQL (вона підписана виробником, захист її пропускає). Щоб psycopg її знайшов,
додаємо папку bin PostgreSQL на початок PATH. Папку можна задати змінною LIBPQ_DIR; якщо її немає —
шукаємо найновішу C:\\Program Files\\PostgreSQL\\<версія>\\bin. На інших системах нічого не робимо.
"""

import os
from pathlib import Path


def add_libpq_to_path() -> None:
    if os.name != "nt":
        return
    explicit = os.environ.get("LIBPQ_DIR")
    candidates = [Path(explicit)] if explicit else sorted(
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"), "PostgreSQL").glob("*/bin"),
        key=lambda p: int(p.parent.name) if p.parent.name.isdigit() else 0,
        reverse=True,
    )
    for folder in candidates:
        if (folder / "libpq.dll").is_file():
            path = os.environ.get("PATH", "")
            if str(folder).lower() not in path.lower():
                os.environ["PATH"] = f"{folder}{os.pathsep}{path}"
            return
