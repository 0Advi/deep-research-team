"""Set or change the password: uv run python -m research_team.password

This signs out every browser. It also reads a password piped to it, for scripts.
"""

import getpass
import sys

from .auth import Auth
from .config import load_settings


def main() -> None:
    auth = Auth(load_settings().data_dir)
    if sys.stdin.isatty():
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Type it again: "):
            sys.exit("The passwords are different. Nothing was changed.")
    else:
        password = sys.stdin.readline().rstrip("\r\n")
    try:
        auth.set_password(password, replace=True)
    except ValueError as error:
        sys.exit(str(error))
    print("Password saved. Every browser was signed out.")


if __name__ == "__main__":
    main()
