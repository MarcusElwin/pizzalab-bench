"""Every PR raises the version in py/pyproject.toml and adds a CHANGELOG.md entry.

The website shows this version, so it must move with every change. The bump
check runs in pull-request CI only, where GITHUB_BASE_REF names the base branch.
"""

import os
import re
import subprocess

import pytest
from packaging.version import Version

from pizzalab.paths import REPO

PYPROJECT = REPO / "py" / "pyproject.toml"
VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.M)


def current() -> Version:
    return Version(VERSION_RE.search(PYPROJECT.read_text()).group(1))


def test_changelog_has_an_entry_for_the_current_version():
    text = (REPO / "CHANGELOG.md").read_text()
    top = re.search(r"^## (\S+)", text, re.M)
    assert top, "CHANGELOG.md has no version entries"
    assert Version(top.group(1)) == current(), (
        f"CHANGELOG.md's newest entry is {top.group(1)}, pyproject says {current()}: add an entry"
    )


@pytest.mark.skipif(not os.environ.get("GITHUB_BASE_REF"), reason="pull-request CI only")
def test_version_is_raised_over_the_base_branch():
    base = os.environ["GITHUB_BASE_REF"]
    subprocess.run(["git", "fetch", "--depth=1", "origin", base], cwd=REPO, check=True)
    old = subprocess.run(
        ["git", "show", "FETCH_HEAD:py/pyproject.toml"], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout
    before = Version(VERSION_RE.search(old).group(1))
    assert current() > before, f"raise the version in py/pyproject.toml above {before} (see CHANGELOG.md)"
