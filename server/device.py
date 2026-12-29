import argparse
import os
import secrets

from server.app import database, digest

parser = argparse.ArgumentParser()
parser.add_argument("action", choices=["add", "revoke", "list"])
parser.add_argument("label", nargs="?")
args = parser.parse_args()
if args.action != "list" and not args.label:
    parser.error("Нужно имя устройства")

with database() as db:
    if args.action == "list":
        for label, in db.execute("SELECT label FROM devices"):
            print(label)
    elif args.action == "revoke":
        db.execute("DELETE FROM devices WHERE label=?", (args.label,))
    else:
        if db.execute("SELECT 1 FROM devices WHERE label=?", (args.label,)).fetchone():
            parser.error("Имя уже используется")
        token = secrets.token_hex(32)
        db.execute("INSERT INTO devices VALUES(?,?)", (digest(token), args.label))
        with open("device-" + secrets.token_hex(8) + ".key", "x", opener=lambda path, flags:
                  os.open(path, flags, 0o600)) as file:
            file.write(token + "\n")
            print(file.name)
