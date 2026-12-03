"""Reject a shared Redis password before the ACL is written or the daemon starts."""

import secrets
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "deploy/redis/start.sh"


@pytest.fixture
def reused_credentials(tmp_path: Path) -> dict[str, str]:
    password = secrets.token_hex(32)
    return {
        "REDISCLI_AUTH": password,
        "COPILOT_REDIS_PASSWORD": password,
        "TMPDIR": str(tmp_path),
        "PATH": str(tmp_path),  # The test cannot start redis-server.
    }


def test_reused_credentials_stop_startup(
    reused_credentials: dict[str, str], tmp_path: Path
) -> None:
    result = subprocess.run(  # noqa: S603 - fixed repository script
        ["/bin/sh", str(SCRIPT)],
        env=reused_credentials,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "Redis and Copilot require different passwords.\n"
    assert not (tmp_path / "skyhaul-users.acl").exists()
