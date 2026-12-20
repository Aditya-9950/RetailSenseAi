"""Create the admin account (or reset its password).

    python -m backend.create_admin --username admin
"""
import argparse
import getpass

from backend.auth import create_admin
from backend.database import SessionLocal, init_db


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or reset a RetailSense admin account")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", help="omit to be asked without echo")
    args = parser.parse_args()

    password = args.password or getpass.getpass("Password (min 8 characters): ")
    init_db()
    with SessionLocal() as db:
        create_admin(db, args.username, password)
    print(f"Admin '{args.username}' is ready.")


if __name__ == "__main__":
    main()
