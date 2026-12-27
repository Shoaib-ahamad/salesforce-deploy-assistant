"""Unit tests for src/sources (GitHub validation, safe ZIP extraction, SF root discovery)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.sources import (
    SourceError,
    clone_github_repo,
    discover_salesforce_roots,
    extract_zip_safely,
    parse_github_url,
    resolve_source,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_parse_github_url_valid_and_normalized() -> None:
    url, owner, repo = parse_github_url("https://github.com/trailheadapps/dreamhouse-lwc/")
    assert url == "https://github.com/trailheadapps/dreamhouse-lwc.git"
    assert owner == "trailheadapps"
    assert repo == "dreamhouse-lwc"

    url2, _, repo2 = parse_github_url("https://github.com/org/my-app.git")
    assert url2 == "https://github.com/org/my-app.git"
    assert repo2 == "my-app"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://github.com/org/repo",
        "https://evil.example.com/org/repo",
        "https://user:pass@github.com/org/repo",
        "https://github.com/only-owner",
        "file:///etc/passwd",
    ],
)
def test_parse_github_url_rejects_unsafe_inputs(bad_url: str) -> None:
    with pytest.raises(SourceError):
        parse_github_url(bad_url)


def test_clone_github_repo_passes_token_via_env_and_cleans_up() -> None:
    captured_paths: list[Path] = []

    def fake_run(cmd, env, **kwargs):
        # Token must NOT appear in argv
        assert "secret-pat-123" not in " ".join(cmd)
        assert env.get("GIT_CONFIG_KEY_0") == "http.https://github.com/.extraheader"
        dest = Path(cmd[-1])
        (dest / "force-app" / "main" / "default" / "classes").mkdir(parents=True)
        (dest / "force-app" / "main" / "default" / "classes" / "Hello.cls").write_text(
            "public with sharing class Hello {}", encoding="utf-8"
        )
        proc = MagicMock()
        proc.returncode = 0
        proc.stderr = ""
        proc.stdout = ""
        return proc

    with patch("src.sources.github.shutil.which", return_value="/usr/bin/git"):
        with patch("src.sources.github.subprocess.run", side_effect=fake_run):
            with clone_github_repo(
                "https://github.com/acme/private-sf",
                branch="develop",
                github_token="secret-pat-123",
            ) as desc:
                captured_paths.append(desc.root_path)
                assert desc.source_type == "github"
                assert desc.display_label == "github.com/acme/private-sf@develop"
                assert desc.root_path.exists()
                assert desc.detected_roots

    # Guaranteed cleanup after context exits
    assert not captured_paths[0].exists()


def test_clone_github_repo_rejects_invalid_branch() -> None:
    with patch("src.sources.github.shutil.which", return_value="/usr/bin/git"):
        with pytest.raises(SourceError, match="Invalid branch"):
            with clone_github_repo("https://github.com/acme/repo", branch="--upload-pack=evil"):
                pass


def test_extract_zip_safely_blocks_zip_slip() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../outside.txt", "boom")

    with pytest.raises(SourceError, match="zip-slip"):
        with extract_zip_safely(buf.getvalue(), display_name="evil.zip"):
            pass


def test_extract_zip_safely_handles_github_wrapper_folder_and_cleans_up() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "repo-main/force-app/main/default/classes/Sample.cls",
            "public with sharing class Sample {}",
        )
        zf.writestr(
            "repo-main/force-app/main/default/classes/Sample.cls-meta.xml",
            '<ApexClass xmlns="http://soap.sforce.com/2006/04/metadata"><apiVersion>60.0</apiVersion><status>Active</status></ApexClass>',
        )

    extracted_dir: Path | None = None
    with extract_zip_safely(buf.getvalue(), display_name="repo-main.zip") as desc:
        extracted_dir = desc.root_path
        assert extracted_dir.exists()
        fmt, roots, _ = discover_salesforce_roots(extracted_dir)
        assert fmt == "sfdx"
        assert any(r.name == "default" for r in roots)

    assert extracted_dir is not None and not extracted_dir.exists()


def test_resolve_source_demo_points_to_bundled_fixture() -> None:
    with resolve_source(demo=True) as desc:
        assert desc.source_type == "demo"
        assert desc.display_label == "demo/sample-sf-app"
        assert desc.root_path == (REPO_ROOT / "tests" / "fixtures" / "sample-sf-app").resolve()
