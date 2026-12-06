"""Start the local PPT AI API with the project's root .env file."""

import sys
from pathlib import Path

from dotenv import load_dotenv

project_root = Path(__file__).resolve().parents[1]
load_dotenv(project_root / ".env", override=True)

# The local Windows setup keeps a few shared packages outside this venv.
shared_site_packages = Path.home() / "AppData/Local/Programs/Python/Python312/Lib/site-packages"
if shared_site_packages.exists():
    sys.path.append(str(shared_site_packages))

import uvicorn

uvicorn.run("app.main:app", host="127.0.0.1", port=8000, log_level="info")
