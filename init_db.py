"""Initialise the database (tables, append-only triggers) and, on first run, create the four role accounts.

    python init_db.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pais_config as config
import pais_services as services

engine, created = services.init_system()
print(f"Database: {config.db_path()}")
if created:
    print("Created accounts (random initial passwords, change them after first sign-in):")
    for user, pw in created.items():
        print(f"  {user:9s} {pw}")
    print(f"Also saved to: {config.data_dir() / 'FIRST_RUN_CREDENTIALS.txt'}  (delete after use)")
else:
    print("Database already initialised; existing users were kept.")
