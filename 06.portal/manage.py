"""Portal administration.

    python3 manage.py init-db
    python3 manage.py add-user <email> <admin|member>     (asks for the password)
    python3 manage.py sync                                (read the task list now)
"""
import getpass
import sys

from werkzeug.security import generate_password_hash

from app import load_config
from db import Database
from provisioner import Provisioner


def main(argv: list[str]) -> int:
    database = Database()
    database.init()
    if argv[:1] == ["init-db"]:
        print("database is ready")
    elif argv[:1] == ["add-user"] and len(argv) == 3 and argv[2] in ("admin", "member"):
        password = getpass.getpass("password: ")
        if len(password) < 10:
            print("password must be at least 10 characters")
            return 1
        database.save_user(argv[1].lower(), generate_password_hash(password), argv[2])
        print(f"saved {argv[1].lower()} ({argv[2]})")
    elif argv[:1] == ["sync"]:
        backend = Provisioner(load_config())
        summaries = backend.get("/tasks")["tasks"]
        members = {item["task"]: backend.get(f"/tasks/{item['task']}")["document"]["identity"].get("members", [])
                   for item in summaries}
        database.replace_tasks(summaries, members)
        print(f"synced {len(summaries)} tasks")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
