"""gh-mcp — thin stdio MCP wrapper around the GitHub CLI.

Why this exists:
    Passing long Markdown bodies (issue/PR text) to ``gh`` through a shell is
    accident-prone: PowerShell here-strings (``@'...'@``), the stop-parsing
    token (``--%``), and quote escaping all bite repeatedly. This server takes
    the body as a JSON argument, writes it to a temp file, and runs
    ``gh ... --body-file <tmp>`` with ``shell=False`` so no shell ever sees the
    text. The recurring failure mode disappears structurally.

Scope (intentionally thin):
    Only the body-bearing operations that actually cause accidents are wrapped:
    issue create / comment / edit, and pr create. Read-only commands
    (``gh issue view`` etc.) carry no body and are left to direct ``gh`` calls.

Auth:
    Uses the existing ``gh auth`` login. No PAT required.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Any

from fastmcp import FastMCP

mcp = FastMCP("gh-mcp")


def _resolve_gh() -> str:
    """Locate the gh executable, falling back to the default Windows path."""
    found = shutil.which("gh")
    if found:
        return found
    fallback = r"C:\Program Files\GitHub CLI\gh.exe"
    if os.path.exists(fallback):
        return fallback
    # Last resort: let subprocess raise a clear error naming "gh".
    return "gh"


GH = _resolve_gh()


def _run_with_body(args: list[str], body: str) -> dict[str, Any]:
    """Write ``body`` to a temp file, append ``--body-file <tmp>``, run gh.

    Args:
        args: gh argument list WITHOUT the body flag (e.g.
            ``["issue", "comment", "5", "--repo", "owner/repo"]``).
        body: the Markdown body to pass via ``--body-file``.

    Returns:
        ``{"ok": bool, "url": str | None, "stdout": str, "stderr": str,
           "exit_code": int}``. ``url`` is the first line of stdout that looks
        like a GitHub URL (gh prints the created issue/PR URL there).
    """
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", delete=False, encoding="utf-8"
        ) as tmp:
            tmp.write(body)
            tmp_path = tmp.name

        cmd = [GH, *args, "--body-file", tmp_path]
        # stdin=DEVNULL: gh must never block waiting for an interactive prompt.
        # With stdin closed, gh runs non-interactively and fails fast instead of
        # hanging forever (the MCP subprocess has no usable stdin). timeout is a
        # belt-and-suspenders guard so a stuck gh can't wedge the server.
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                stdin=subprocess.DEVNULL,
                timeout=60,
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "ok": False,
                "url": None,
                "stdout": (exc.stdout or "") if isinstance(exc.stdout, str) else "",
                "stderr": f"gh timed out after 60s: {' '.join(cmd[:3])} ...",
                "exit_code": -1,
            }

        stdout = (proc.stdout or "").strip()
        url = next(
            (ln.strip() for ln in stdout.splitlines() if ln.strip().startswith("http")),
            None,
        )
        return {
            "ok": proc.returncode == 0,
            "url": url,
            "stdout": stdout,
            "stderr": (proc.stderr or "").strip(),
            "exit_code": proc.returncode,
        }
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


@mcp.tool
def gh_issue_create(
    repo: str,
    title: str,
    body: str,
    labels: list[str] | None = None,
) -> dict[str, Any]:
    """Create a GitHub issue. Body is passed via a temp file (no shell quoting).

    Args:
        repo: ``owner/repo`` (required; do not rely on gh's default-repo guess).
        title: issue title.
        body: issue body Markdown.
        labels: optional list of label names.
    """
    args = ["issue", "create", "--repo", repo, "--title", title]
    for label in labels or []:
        args += ["--label", label]
    return _run_with_body(args, body)


@mcp.tool
def gh_issue_comment(repo: str, number: int, body: str) -> dict[str, Any]:
    """Add a comment to an issue (or PR). Body is passed via a temp file.

    Args:
        repo: ``owner/repo``.
        number: issue or PR number.
        body: comment body Markdown.
    """
    args = ["issue", "comment", str(number), "--repo", repo]
    return _run_with_body(args, body)


@mcp.tool
def gh_issue_edit(repo: str, number: int, body: str) -> dict[str, Any]:
    """Replace an issue's body. Body is passed via a temp file.

    Args:
        repo: ``owner/repo``.
        number: issue number.
        body: new issue body Markdown (replaces the existing body).
    """
    args = ["issue", "edit", str(number), "--repo", repo]
    return _run_with_body(args, body)


@mcp.tool
def gh_pr_create(
    base: str,
    title: str,
    body: str,
    repo: str | None = None,
    draft: bool = False,
) -> dict[str, Any]:
    """Create a pull request. Body is passed via a temp file (no shell quoting).

    The current branch must already be pushed to the remote; this wraps
    ``gh pr create`` only, not the push.

    Args:
        base: base branch (e.g. ``master``).
        title: PR title.
        body: PR body Markdown.
        repo: optional ``owner/repo``; omit to use the current repo.
        draft: create as draft when True.
    """
    args = ["pr", "create", "--base", base, "--title", title]
    if repo:
        args += ["--repo", repo]
    if draft:
        args.append("--draft")
    return _run_with_body(args, body)


if __name__ == "__main__":
    mcp.run()
