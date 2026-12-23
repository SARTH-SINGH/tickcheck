"""What must stay true about the workflows that publish something."""

import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).parents[2]
PUBLISHING = ("release.yml", "docs.yml")
EXTRAS_STEP = "Check that every extra in the package is used and documented"


def load(name: str) -> dict[Any, Any]:
    text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
    loaded: dict[Any, Any] = yaml.safe_load(text)
    return loaded


def triggers(name: str) -> dict[str, Any]:
    # YAML 1.1 reads the key `on` as the boolean true.
    found: dict[str, Any] = load(name)[True]
    return found


def steps(name: str) -> list[dict[str, Any]]:
    return [step for job in load(name)["jobs"].values() for step in job["steps"]]


@pytest.mark.parametrize("name", PUBLISHING)
def test_actions_are_pinned_to_a_commit(name: str) -> None:
    used = [step["uses"] for step in steps(name) if "uses" in step]
    assert used
    for action in used:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), action


@pytest.mark.parametrize("name", PUBLISHING)
def test_no_stored_secret_is_read(name: str) -> None:
    text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
    assert "secrets." not in text
    assert "password:" not in text


@pytest.mark.parametrize(
    ("name", "publishers"),
    [("release.yml", {"testpypi", "pypi"}), ("docs.yml", {"deploy"})],
)
def test_only_publishing_jobs_get_more_than_read(name: str, publishers: set[str]) -> None:
    workflow = load(name)
    assert workflow["permissions"] == {"contents": "read"}
    with_token = set()
    for job_name, job in workflow["jobs"].items():
        permissions = job.get("permissions", {})
        if permissions.get("id-token") == "write":
            with_token.add(job_name)
        if job_name not in publishers:
            assert "write" not in permissions.values(), job_name
    assert with_token == publishers


def test_a_run_by_hand_is_a_dry_run_unless_said_otherwise() -> None:
    assert triggers("release.yml")["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True


def test_each_index_has_its_own_environment_and_condition() -> None:
    jobs = load("release.yml")["jobs"]
    assert jobs["testpypi"]["environment"]["name"] == "testpypi"
    assert jobs["pypi"]["environment"]["name"] == "pypi"
    assert jobs["testpypi"]["if"] == "github.event_name == 'workflow_dispatch' && inputs.dry_run"
    # A pull request or a branch can never reach the real index.
    assert jobs["pypi"]["if"] == (
        "startsWith(github.ref, 'refs/tags/v') && (github.event_name == 'push' || "
        "(github.event_name == 'workflow_dispatch' && !inputs.dry_run))"
    )


def test_the_trial_index_is_named_and_the_real_one_is_the_default() -> None:
    jobs = load("release.yml")["jobs"]
    trial = jobs["testpypi"]["steps"][-1]["with"]
    real = jobs["pypi"]["steps"][-1].get("with", {})
    assert trial["repository-url"] == "https://test.pypi.org/legacy/"
    assert "repository-url" not in real
    assert "skip-existing" not in real


def test_the_docs_are_deployed_from_main_only() -> None:
    assert triggers("docs.yml")["push"] == {"branches": ["main"]}
    assert load("docs.yml")["jobs"]["deploy"]["if"] == "github.ref == 'refs/heads/main'"


def test_a_release_without_a_description_is_refused() -> None:
    # `--strict` turns twine's warning about a missing description into a failure.
    commands = [step.get("run", "") for step in load("release.yml")["jobs"]["build"]["steps"]]
    assert "uvx twine@7.0.0 check --strict dist/*" in commands


def extras_step() -> dict[str, Any]:
    (step,) = [s for s in steps("release.yml") if s.get("name") == EXTRAS_STEP]
    return step


def run_extras_step(
    folder: Path, extras: list[str], code: str = "import duckdb\n    import dagster\n"
) -> subprocess.CompletedProcess[str]:
    """Run the step's script on a wheel that offers these extras, next to these docs."""
    metadata = "Name: tickcheck\n" + "".join(f"Provides-Extra: {extra}\n" for extra in extras)
    (folder / "dist").mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / "dist" / "tickcheck-1.0.0-py3-none-any.whl", "w") as wheel:
        wheel.writestr("tickcheck-1.0.0.dist-info/METADATA", metadata)
        wheel.writestr("tickcheck/used.py", code)
    bash = shutil.which("bash")
    assert bash
    return subprocess.run(
        [bash, "-eo", "pipefail", "-c", extras_step()["run"]],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_a_release_with_an_extra_no_page_mentions_is_refused(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text('pip install "tickcheck[duckdb]"\n', encoding="utf-8")

    done = run_extras_step(tmp_path, ["dagster", "docs", "duckdb"])

    assert done.returncode == 1, done.stdout + done.stderr
    assert "tickcheck[dagster]" in done.stdout
    assert "tickcheck[duckdb]" not in done.stdout


def test_a_release_whose_extras_are_all_documented_goes_on(tmp_path: Path) -> None:
    (tmp_path / "docs" / "integrations").mkdir(parents=True)
    (tmp_path / "README.md").write_text('pip install "tickcheck[duckdb]"\n', encoding="utf-8")
    page = tmp_path / "docs" / "integrations" / "dagster.md"
    page.write_text('pip install "tickcheck[dagster]"\n', encoding="utf-8")

    # `docs` builds the documentation, so no page has to offer it to users.
    done = run_extras_step(tmp_path, ["dagster", "docs", "duckdb"])

    assert done.returncode == 0, done.stdout + done.stderr


def test_a_release_with_an_extra_no_code_imports_is_refused(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    readme = 'pip install "tickcheck[duckdb]"\npip install "tickcheck[dagster]"\n'
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")

    done = run_extras_step(tmp_path, ["dagster", "duckdb"], code="import duckdb\n# dagster\n")

    assert done.returncode == 1, done.stdout + done.stderr
    assert "no module in the package imports dagster" in done.stdout
    assert "imports duckdb" not in done.stdout


def test_the_extras_are_looked_at_when_a_version_is_tagged() -> None:
    assert extras_step()["if"] == "startsWith(github.ref, 'refs/tags/')"
