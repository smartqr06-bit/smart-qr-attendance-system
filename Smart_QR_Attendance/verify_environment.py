"""Verify that all runtime and PDF-export dependencies are importable."""
from __future__ import annotations

import importlib
import sys

REQUIRED_IMPORTS = (
    "flask",
    "werkzeug.security",
    "qrcode",
    "PIL",
    "itsdangerous",
    "reportlab",
    "reportlab.lib.colors",
    "reportlab.lib.pagesizes",
    "reportlab.lib.styles",
    "reportlab.platypus",
    "reportlab.lib.units",
)


def main() -> int:
    print(f"Python: {sys.version.split()[0]}")
    print(f"Interpreter: {sys.executable}")
    if sys.version_info < (3, 10):
        print("ERROR: Python 3.10 or newer is required.")
        return 1

    missing: list[str] = []
    for module_name in REQUIRED_IMPORTS:
        try:
            importlib.import_module(module_name)
        except Exception as exc:  # Report broken installations as well as missing modules.
            missing.append(module_name)
            print(f"MISSING / BROKEN: {module_name} ({type(exc).__name__}: {exc})")

    if missing:
        print("\nSome dependencies are unavailable.")
        print("Run INSTALL_AND_RUN.bat, or install them with:")
        print("  .venv\\Scripts\\python.exe -m pip install -r requirements.txt")
        return 1

    print("\nSUCCESS: all application and PDF-report imports are available.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
