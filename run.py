"""Start the AutoSys development server.

Usage:
    python run.py

Set FLASK_CONFIG to choose a configuration (default: "development").
Set PORT to change the port (default: 5001).
"""
import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5001)))
