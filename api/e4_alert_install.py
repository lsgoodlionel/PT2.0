"""Install the disposable private alert ledger before the API and worker start."""
import os
from pathlib import Path

from ptbe.e4_admin_alert import AlertService


def main():
    if os.environ.get("APP_ENV") != "test" or not os.environ.get("PT2_PROJECT_NAME", "").startswith("pt2_r29_i1_alerteng_"):
        raise SystemExit("isolated alert install only")
    path = Path(os.environ["PTBE_E4_ALERT_LEDGER"])
    if path.exists():
        if path.stat().st_mode & 0o077:
            raise SystemExit("unsafe alert ledger permissions")
        return
    AlertService.install(path)


if __name__ == "__main__":
    main()
