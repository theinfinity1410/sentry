from pathlib import Path

import pytest

from sentry.runtime.config import load_config


def test_load_config_resolves_roots_relative_to_file(tmp_path: Path) -> None:
    config_file = tmp_path / "conf" / "runtime.yaml"
    config_file.parent.mkdir()
    config_file.write_text(
        "version: 1\nrepositories:\n  app:\n    kind: local\n    root: ../checkout\n"
        "profiles:\n  dev:\n    allow: [repo.app.search]\n    max_calls: 5\n",
        encoding="utf-8",
    )
    config = load_config(config_file)
    assert config.repositories["app"].root == (tmp_path / "checkout").resolve()
    assert config.profiles["dev"].tool_limits == {}
    assert config.source == config_file.resolve()


@pytest.mark.parametrize(
    "body",
    [
        "version: 1\nversion: 1\nprofiles: {dev: {max_calls: 1}}\n",
        "version: 2\nprofiles: {dev: {max_calls: 1}}\n",
        "version: 1\nextra: true\nprofiles: {dev: {max_calls: 1}}\n",
        "version: 1\nrepositories: {app: {kind: local}}\nprofiles: {dev: {max_calls: 1}}\n",
        "version: 1\nprofiles: {dev: {allow: [repo.missing.read], max_calls: 1}}\n",
    ],
)
def test_rejects_invalid_config_before_runtime_start(tmp_path: Path, body: str) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(Exception):
        load_config(path)


def test_profiles_can_share_repository_with_distinct_authority(tmp_path: Path) -> None:
    path = tmp_path / "runtime.yaml"
    path.write_text(
        "version: 1\nrepositories: {app: {kind: local, root: .}}\nprofiles:\n"
        "  dev: {allow: [repo.app.search], max_calls: 8}\n"
        "  assistant: {allow: [repo.app.read], read_paths: {app: [notes/**]}, max_calls: 2}\n",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.profiles["dev"].allow != config.profiles["assistant"].allow
    assert config.profiles["assistant"].read_paths == {"app": ["notes/**"]}

@pytest.mark.parametrize("grant", ["repo.app.write", "repo.app.read.more", "bogus"])
def test_unknown_operation_is_rejected(tmp_path, grant):
    path = tmp_path / "runtime.yaml"
    path.write_text(
        "version: 1\nrepositories: {app: {kind: local, root: .}}\n"
        f"profiles: {{dev: {{allow: [{grant}], max_calls: 1}}}}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unsupported"):
        load_config(path)
