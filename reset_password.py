"""Emergency password reset for a user (run on the machine that hosts the database).

    python reset_password.py admin
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pais_db as db
import pais_security as security
import pais_services as services

if len(sys.argv) != 2:
    sys.exit("usage: python reset_password.py <username>")
engine, _ = services.init_system()
pw = getpass.getpass("New password: ")
problems = security.password_problems(pw)
if problems:
    sys.exit("Password must contain " + ", ".join(problems))
with db.session(engine) as s:
    u = s.query(db.User).filter(db.User.username == sys.argv[1].lower()).first()
    if not u:
        sys.exit("No such user")
    u.password_hash, u.must_change_password, u.failed_attempts, u.locked_until = security.hash_password(pw), True, 0, None
    s.commit()
db.log_audit(engine, "cli", "System", "password_reset_cli", sys.argv[1], {})
print("Password reset; the user must change it at next sign-in.")
