"""
Sign everyone out.

`python run.py` runs this at every start, so the app always opens at the sign-in page.
Use `python run.py --keep-sessions` to stay signed in between starts.

    python -m scripts.sign_out_all
"""
from __future__ import annotations

from app.db.session import SessionLocal
from app.services.auth import end_all_sessions


def main() -> None:
    with SessionLocal() as db:
        ended = end_all_sessions(db)
    print(f"[HRMS] Signed everyone out ({ended} saved sign-ins ended): the app opens at the sign-in page.", flush=True)


if __name__ == "__main__":
    main()
