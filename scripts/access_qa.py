"""Run the access candidate in a clean process working directory (Python -I)."""

import argparse
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TESTS = [
    "test_portal_http",
    "test_portal_security_audit",
    "test_access_upstream_decoder",
    "test_user_access_mvp",
    "test_user_bound_boundary",
    "test_pipeline_failclosed",
    "test_admin_rbac",
    "test_credential_lifecycle",
    "test_token_lifecycle",
    "test_token_scope",
    "test_policy",
    "test_scope_join_subqueries",
    "test_mcp_handoff",
    "test_introspect",
    "test_admin_templates",
    "test_admin_ux_fixes",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "suite", choices=["unit", "browser", "sqlite", "mysql", "postgres", "upstream"]
    )
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if not sys.flags.isolated or not __debug__:
        parser.error("Run python -I scripts/access_qa.py without -O")
    for name in list(os.environ):
        if name.upper().startswith(
            (
                "GATEWAY_",
                "TEST_",
                "PYTEST_",
                "PLAYWRIGHT_",
                "CHROMIUM_",
                "ACCESS_",
                "DOCKER_",
                "PG",
                "MYSQL_",
            )
        ):
            del os.environ[name]
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    if args.chromium:
        os.environ["CHROMIUM_EXECUTABLE_PATH"] = str(args.chromium.resolve(strict=True))
    if args.screenshots:
        os.environ["ACCESS_SCREENSHOTS"] = str(args.screenshots.resolve())
    sys.path.insert(0, str(ROOT))
    cwd = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="access-", dir=ROOT) as tmp:
        try:
            os.chdir(tmp)
            os.environ["TEMP"] = os.environ["TMP"] = tempfile.tempdir = tmp
            if args.suite == "upstream":
                from tests.management.access_upstream import run

                return run()
            if args.suite in ("sqlite", "mysql", "postgres"):
                from tests.management.access_upgrade import run

                return run(args.suite)
            import pytest

            files = (
                [f"unit/{test}.py" for test in TESTS]
                if args.suite == "unit"
                else ["browser/test_access_live.py", "browser/test_portal_layout.py"]
            )
            return pytest.main(
                [
                    "-p",
                    "pytest_asyncio.plugin",
                    "-q",
                    "--tb=short",
                    *(str(ROOT / "tests" / file) for file in files),
                ]
            )
        finally:
            os.chdir(cwd)


if __name__ == "__main__":
    sys.exit(main())
