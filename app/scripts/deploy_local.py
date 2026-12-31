"""Apply local application migrations before rebuilding the API service."""

import json
import subprocess
from pathlib import Path

from app.scripts.migrate import run_migrations

ROOT = Path(__file__).resolve().parents[2]


def deploy_local() -> int:
    migration_status = run_migrations()
    if migration_status != 0:
        print(
            json.dumps(
                {
                    "event": "local_rollout_blocked",
                    "reason": "migration_failed",
                    "migration_exit_code": migration_status,
                },
                sort_keys=True,
            )
        )
        return migration_status

    try:
        process = subprocess.run(
            ["docker", "compose", "up", "-d", "--build", "api"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        print(
            json.dumps(
                {
                    "event": "local_rollout_failed",
                    "reason": "process_start_error",
                    "error_type": type(exc).__name__,
                },
                sort_keys=True,
            )
        )
        return 1

    if process.returncode != 0:
        print(
            json.dumps(
                {
                    "event": "local_rollout_failed",
                    "reason": "compose_nonzero_exit",
                    "exit_code": process.returncode,
                },
                sort_keys=True,
            )
        )
        return process.returncode

    print(json.dumps({"event": "local_rollout_succeeded"}, sort_keys=True))
    return 0


def main() -> None:
    raise SystemExit(deploy_local())


if __name__ == "__main__":
    main()
