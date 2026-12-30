import os

import pytest

from src.repo_overview import ROOT_ENV, build_overview, configured_root, repo_overview


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    write(root, "App.Domain/Claim.cs", "namespace App.Domain;\npublic sealed record Claim(string Text);\n")
    write(root, "App.Cli/Program.cs", "using App.Domain;\nusing System.Text;\nnamespace App.Cli;\ninternal static class Program { }\n")
    write(root, "App.Cli/App.Cli.csproj", '<Project><ItemGroup><ProjectReference Include="..\\App.Domain\\App.Domain.csproj" /></ItemGroup></Project>\n')
    write(root, "App.Domain/App.Domain.csproj", "<Project />\n")
    write(root, "web/src/main.ts", "import { helper } from './lib/helper';\nimport React from 'react';\n")
    write(root, "web/src/lib/helper.ts", "export function helper() {}\n")
    write(root, "tools/run.py", "from tools.util.paths import here\n")
    write(root, "tools/util/paths.py", "class Here:\n    pass\n")
    write(root, "bin/Debug/Generated.cs", "namespace Ignored;\n")
    write(root, "node_modules/pkg/index.js", "module.exports = {}\n")
    write(root, "secret.bin", "not text")
    return root


def test_overview_lists_files_without_bodies(repo):
    overview = build_overview(repo.resolve())
    paths = {f["path"] for f in overview["files"]}
    assert "App.Domain/Claim.cs" in paths
    assert not any(p.startswith(("bin/", "node_modules/")) or p == "secret.bin" for p in paths)
    claim = next(f for f in overview["files"] if f["path"] == "App.Domain/Claim.cs")
    assert claim == {"path": "App.Domain/Claim.cs", "folder": "App.Domain", "language": "C#", "lines": 2, "types": ["Claim"]}
    assert overview["contains_file_bodies"] is False and overview["is_sample"] is False
    assert "public sealed record" not in repr(overview)
    assert overview["lines_by_language"]["C#"] == 6
    assert overview["file_count"] == len(overview["files"]) == 8


def test_overview_links_folders_across_languages(repo):
    links = {(d["from"], d["to"]): d["references"] for d in build_overview(repo.resolve())["folder_dependencies"]}
    # using App.Domain and the ProjectReference both point from the CLI at the domain.
    assert links[("App.Cli", "App.Domain")] == 2
    assert links[("web/src", "web/src/lib")] == 1
    assert links[("tools", "tools/util")] == 1
    assert ("App.Domain", "App.Cli") not in links


def test_tool_is_off_until_a_folder_is_configured(monkeypatch, repo):
    monkeypatch.delenv(ROOT_ENV, raising=False)
    assert configured_root() is None
    assert repo_overview.invoke({})["error"] == "not_configured"
    monkeypatch.setenv(ROOT_ENV, str(repo / "missing"))
    assert repo_overview.invoke({})["error"] == "not_configured"
    monkeypatch.setenv(ROOT_ENV, str(repo))
    assert repo_overview.invoke({})["file_count"] == 8
    assert repo_overview.args == {}


def test_router_learns_repo_data_exists_only_when_configured(monkeypatch, repo):
    # Jev routed "an interactive map of my repo" to text because it could not
    # know the data was retrievable; text removes every rendering tool.
    from src.visualization_router import request_options

    monkeypatch.setenv("TYPESAFE_API_KEY", "test-jev")
    instructions = lambda: request_options([])["json"]["questions"]["visualization"]["instructions"]
    monkeypatch.delenv(ROOT_ENV, raising=False)
    assert "repo" not in instructions()
    monkeypatch.setenv(ROOT_ENV, str(repo))
    assert "repo or codebase" in instructions() and "interactive_diagram" in instructions()


def test_links_cannot_escape_the_configured_folder(tmp_path, repo):
    outside = tmp_path / "outside"
    write(outside, "Private.cs", "namespace Outside;\npublic class Private { }\n")
    try:
        os.symlink(outside, repo / "linked", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable on this machine")
    paths = {f["path"] for f in build_overview(repo.resolve())["files"]}
    assert not any("Private.cs" in p for p in paths)


def test_file_cap_marks_the_result_truncated(monkeypatch, repo):
    monkeypatch.setattr("src.repo_overview.MAX_FILES", 3)
    overview = build_overview(repo.resolve())
    assert overview["truncated"] is True and overview["file_count"] == 3
