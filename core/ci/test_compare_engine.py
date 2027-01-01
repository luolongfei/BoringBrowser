# SPDX-License-Identifier: GPL-3.0-only
"""A benchmark must never silently substitute a different Chromium build."""

import unittest

from compare_engine import BENCH, NAME, PARTS, validate


class ComparisonTest(unittest.TestCase):
    def test_only_the_pinned_run_and_artifact_match(self):
        sha = "a" * 40
        repo = dict(id=7, full_name="owner/repo")
        common = dict(id=8, head_branch=BENCH, head_sha=sha)
        run = dict(
            **common,
            event="workflow_dispatch",
            status="completed",
            conclusion="success",
            path=PARTS,
            repository=repo,
            head_repository=repo,
        )
        parent = dict(**common, repository_id=7, head_repository_id=7)
        data = dict(
            id=42,
            name=NAME,
            expired=False,
            digest="sha256:" + "b" * 64,
            workflow_run=parent,
        )
        pins = (repo["full_name"], "8", sha)
        validate(run, data, *pins)
        for change in (
            dict(path="other"),
            dict(conclusion="failure"),
            dict(id=9),
            dict(head_branch="main"),
            dict(head_sha="c" * 40),
            dict(event="pull_request"),
            dict(head_repository=dict(repo, id=88)),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(run | change, data, *pins)
        for change in (
            dict(digest="invalid"),
            dict(expired=True),
            dict(name="other"),
            dict(workflow_run=parent | dict(head_repository_id=6)),
            dict(workflow_run=parent | dict(id=10)),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(run, data | change, *pins)
