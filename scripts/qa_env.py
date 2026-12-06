"""Create QA's ignored, isolated Compose environment without printing its secret."""

from pathlib import Path
import secrets


target = Path(".env.qa")
if target.exists():
    print("Existing .env.qa preserved")
else:
    target.write_text(
        "COMPOSE_PROJECT_NAME=pt2_qa\n"
        "API_PORT=18180\n"
        "WEB_PORT=18181\n"
        f"DB_PASSWORD={secrets.token_urlsafe(32)}\n"
    )
    target.chmod(0o600)
    print("Created ignored QA environment; secret withheld")
