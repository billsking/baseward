"""Exercise the same CLI as the engine matrix without a database or real test settings."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_manual_filter_covers_exactly_the_matrix_engines():
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/compat.yml").read_text(encoding="utf-8")
    )
    job = workflow["jobs"]["verify"]
    engines = {entry["engine"] for entry in job["strategy"]["matrix"]["include"]}
    selector = next(step for step in job["steps"] if step.get("id") == "select")
    choices = next(
        line.strip()
        for line in selector["run"].splitlines()
        if line.strip().startswith('""|')
    )
    assert set(choices.split(")", 1)[0].split("|")) == engines | {'""'}


@pytest.fixture
def run_compat(tmp_path):
    script = Path("scripts/verify_compat.py")
    (tmp_path / script.parent).mkdir()
    shutil.copyfile(ROOT / script, tmp_path / script)
    suite = tmp_path / "tests" / "integration"
    suite.mkdir(parents=True)
    output = tmp_path / "github-output"
    env = os.environ.copy()
    env.pop("PYTEST_PLUGINS", None)
    env.pop("PYTEST_DISABLE_PLUGIN_AUTOLOAD", None)
    env["GITHUB_OUTPUT"] = str(output)
    # Neither pytest.ini nor inherited options should silently narrow the suite.
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\naddopts = -k first\n", encoding="utf-8"
    )

    def run(source, *args, addopts="", extra_env=None):
        (suite / "test_sample.py").write_text(
            "import pytest\n" + source, encoding="utf-8"
        )
        if output.is_file():
            output.unlink()
        result = subprocess.run(
            [sys.executable, str(script), *args],
            cwd=tmp_path,
            env={**env, "PYTEST_ADDOPTS": addopts, **(extra_env or {})},
            capture_output=True,
            text=True,
            timeout=30,
        )
        counts = next((line for line in output.read_text(encoding="utf-8").splitlines() if line.startswith("counts=")), "") if output.is_file() else ""
        return result, counts

    return run


def test_complete_run_reports_only_counts(run_compat):
    result, counts = run_compat("def test_first(): pass\ndef test_second(): pass")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        counts
        == "counts=selected=2 passed=2 failed=0 errors=0 skipped=0 xpassed=0 deselected=0"
    )
    assert counts.removeprefix("counts=") in result.stdout


@pytest.mark.parametrize(
    ("source", "code", "expected"),
    [
        ("def test_first(): pytest.skip('private reason')", 1, "skipped=1"),
        (
            "def test_first(): pass\ndef test_second(): pytest.skip('private reason')",
            1,
            "passed=1",
        ),
        ("@pytest.mark.xfail\ndef test_first(): assert False", 1, "skipped=1"),
        ("@pytest.mark.xfail\ndef test_first(): pass", 1, "xpassed=1"),
        ("def test_first(): assert False, 'private value'", 1, "failed=1"),
        ("def test_first(missing_fixture): pass", 1, "errors=1"),
        ("def test_first(): pytest.exit('stop', returncode=0)", 1, "passed=0"),
        ("raise RuntimeError('private collection error')", 2, "errors=1"),
        ("", 5, "selected=0"),
    ],
)
def test_incomplete_run_or_pytest_failure(run_compat, source, code, expected):
    result, counts = run_compat(source)
    assert result.returncode == code, result.stdout + result.stderr
    assert expected in counts
    assert "private" not in counts


def test_module_skip_is_visible_even_when_every_collected_test_passes(
    run_compat, tmp_path
):
    module = tmp_path / "tests/integration/test_optional.py"
    module.write_text(
        "import pytest\npytest.skip('missing engine', allow_module_level=True)"
    )
    result, counts = run_compat("def test_first(): pass")
    assert result.returncode == 1
    assert "selected=1 passed=1" in counts and "skipped=1" in counts


def test_deselection_blocks_a_partial_pass(run_compat, tmp_path):
    (tmp_path / "tests/integration/conftest.py").write_text(
        "def pytest_collection_modifyitems(config, items):\n"
        "    config.hook.pytest_deselected(items=[items.pop()])\n"
    )
    result, counts = run_compat("def test_first(): pass\ndef test_second(): pass")
    assert result.returncode == 1
    assert "selected=1 passed=1" in counts and "deselected=1" in counts


@pytest.mark.parametrize("change", ["items.pop()", "items[1] = items[0]"])
def test_silent_filter_or_substitution_blocks_verification(
    run_compat, tmp_path, change
):
    (tmp_path / "tests/integration/conftest.py").write_text(
        f"def pytest_collection_modifyitems(items):\n    {change}\n"
    )
    result, counts = run_compat("def test_first(): pass\ndef test_second(): pass")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "deselected=1" in counts


def test_reordering_preserves_the_complete_suite(run_compat, tmp_path):
    (tmp_path / "tests/integration/conftest.py").write_text(
        "def pytest_collection_modifyitems(items): items.reverse()\n"
    )
    result, counts = run_compat("def test_first(): pass\ndef test_second(): pass")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "selected=2 passed=2" in counts


def test_environment_plugin_rejected_before_import(run_compat, tmp_path):
    (tmp_path / "local_filter.py").write_text(
        "from pathlib import Path\nPath('loaded').touch()\n"
        "def pytest_collection_modifyitems(items): items.pop()\n"
    )
    result, counts = run_compat(
        "def test_first(): pass\ndef test_second(): assert False",
        extra_env={"PYTEST_PLUGINS": "local_filter", "PYTHONPATH": str(tmp_path)},
    )
    assert result.returncode == 2 and "PYTEST_PLUGINS" in result.stderr
    assert not (tmp_path / "loaded").exists() and not counts


def test_autoload_is_disabled_but_async_tests_still_run(run_compat, tmp_path):
    metadata = tmp_path / "local_filter-1.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: local-filter\nVersion: 1\n")
    (metadata / "entry_points.txt").write_text("[pytest11]\nfilter = local_filter\n")
    (tmp_path / "local_filter.py").write_text(
        "raise RuntimeError('unexpected plugin')\n"
    )
    result, counts = run_compat(
        "@pytest.mark.asyncio\nasync def test_first(): pass",
        extra_env={"PYTHONPATH": str(tmp_path)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "selected=1 passed=1" in counts


def test_failed_teardown_does_not_count_as_a_pass(run_compat):
    result, counts = run_compat(
        "@pytest.fixture\ndef engine():\n    yield\n    raise RuntimeError()\n"
        "def test_first(engine): pass"
    )
    assert result.returncode == 1
    assert "passed=0 failed=0 errors=1" in counts


def test_strict_entry_enables_database_cleanup_errors(run_compat, tmp_path):
    # Use the real pytest setting and fixture. Unknown -o names are silently ignored.
    (tmp_path / "tests/integration/conftest.py").write_text(
        f"import sys\nsys.path.insert(0, {str(ROOT)!r})\n"
        "from tests.integration.conftest import pytest_addoption, strict_database_cleanup\n",
        encoding="utf-8",
    )
    result, counts = run_compat("""
import asyncio
from tests.integration.databases import temporary_engine
from tests.unit.test_temporary_databases import FakeEngine

@pytest.fixture
def engine(strict_database_cleanup):
    yield
    async def cleanup():
        async with temporary_engine(FakeEngine(blocked=["mine"]), ["mine"], strict=strict_database_cleanup):
            pass
    asyncio.run(cleanup())

def test_first(engine): pass
""")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "cleanup failed for mine" in result.stdout
    assert "private driver detail" not in result.stdout + result.stderr
    assert "passed=0 failed=0 errors=1" in counts
    assert "mine" not in counts


@pytest.mark.parametrize(("source", "code"), [("", 5), ("def test_first(): pass", 1)])
def test_output_failure_preserves_pytest_errors(run_compat, tmp_path, source, code):
    (tmp_path / "github-output").mkdir()
    result, _ = run_compat(source)
    assert result.returncode == code
    assert "GITHUB_OUTPUT" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    ("args", "addopts"), [(("-k", "first"), ""), ((), "--collect-only")]
)
def test_reject_options_before_running_fixtures(run_compat, args, addopts):
    result, counts = run_compat(
        "raise RuntimeError('should not run')", *args, addopts=addopts
    )
    assert result.returncode == 2
    assert "should not run" not in result.stdout + result.stderr
    assert counts == ""


def test_single_instance_scope_excludes_only_join_module(run_compat, tmp_path):
    suite = tmp_path / "tests/integration"
    (suite / "test_join_query.py").write_text("def test_join(): assert False")
    (suite / "test_other.py").write_text("def test_other(): pass")
    result, counts = run_compat("def test_first(): pass", "--single-instance")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "selected=2 passed=2" in counts and "deselected=0" in counts
    assert "scope=single-instance" in (tmp_path / "github-output").read_text()
    result, counts = run_compat("def test_first(): pass")
    assert result.returncode == 1
    assert "failed=1" in counts


def test_single_instance_scope_rejects_other_skips(run_compat, tmp_path):
    (tmp_path / "tests/integration/test_join_query.py").write_text("def test_join(): pass")
    result, counts = run_compat("def test_first(): pytest.skip('unexpected')", "--single-instance")
    assert result.returncode == 1 and "skipped=1" in counts
