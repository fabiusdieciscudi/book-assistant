# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""--max-requests, shared by grammarcheck and llmtask: the commands stop when the limit is reached."""

import pytest

import test_grammarcheck as grammarcheck
import test_llmtask as llmtask


@pytest.fixture
def chapter(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    path = tmp_path / "cap01.txt"
    path.write_text(grammarcheck.CHAPTER, encoding="utf-8")         # paragraphs at lines 2, 3 and 5
    (tmp_path / "task.md").write_text("Commenta il paragrafo.\n", encoding="utf-8")
    return path


def grammarcheck_run(chapter, *options):
    command, args = grammarcheck.make_args(chapter, "--llm-parallel", "1", *options)
    client = grammarcheck.FakeClient(grammarcheck.standard_answer)
    grammarcheck.run(command, args, client)
    return client


def llmtask_run(path, *options):
    folder = path if path.is_dir() else path.parent
    command, args = llmtask.make_args(path, "--prompt-file", str(folder / "task.md"), "--unit", "paragraph",
                                      "--llm-parallel", "1", *options)
    client = llmtask.FakeClient(lambda user: "Commento.")
    command.client_factory = lambda: client
    command.run(args)
    return client


def test_grammarcheck_stops_at_the_limit(chapter, capsys):
    client = grammarcheck_run(chapter, "--no-cache", "--max-requests", "2")
    out, err = capsys.readouterr()
    assert len(client.requests) == 2
    assert "CONG-03" in out and "CONG-04" in out
    assert "Stopping: --max-requests 2 reached." in err
    assert "— 2 paragraphs (0 from cache)" in err


def test_the_cached_paragraphs_after_the_limit_are_not_shown(chapter, capsys):
    grammarcheck_run(chapter, "--paragraphs", "5")                  # the last paragraph, now in the cache
    capsys.readouterr()
    client = grammarcheck_run(chapter, "--max-requests", "1")
    err = capsys.readouterr().err
    assert len(client.requests) == 1
    assert "1 paragraphs (0 from cache)" in err


def test_the_requests_of_a_paragraph_are_not_split(chapter, capsys):
    client = grammarcheck_run(chapter, "--no-cache", "--runs", "2", "--max-requests", "3")
    err = capsys.readouterr().err
    assert len(client.requests) == 2                                # the second paragraph would need 2 more
    assert "1 paragraphs" in err and "Stopping: --max-requests 3 reached." in err


def test_without_reaching_the_limit_nothing_changes(chapter, capsys):
    client = grammarcheck_run(chapter, "--no-cache", "--max-requests", "3")
    err = capsys.readouterr().err
    assert len(client.requests) == 3 and "Stopping" not in err


def test_the_limit_is_ignored_in_dry_run(chapter, capsys):
    command, args = grammarcheck.make_args(chapter, "--dry-run", "--no-cache", "--max-requests", "1")
    command.run(args)
    err = capsys.readouterr().err
    assert "3 requests to send" in err and "Stopping" not in err


def test_the_limit_must_be_positive(chapter):
    command, args = grammarcheck.make_args(chapter, "--max-requests", "0")
    with pytest.raises(ValueError, match="--max-requests must be at least 1"):
        command.run(args)


def test_llmtask_stops_at_the_limit_and_skips_the_following_files(chapter, capsys):
    (chapter.parent / "cap02.txt").write_text(grammarcheck.CHAPTER, encoding="utf-8")
    client = llmtask_run(chapter.parent, "--no-cache", "--max-requests", "4")
    out, err = capsys.readouterr()
    assert len(client.requests) == 4                                # cap01: 4 paragraphs, title included
    assert "cap01.txt[5]:\nCommento." in out and "cap02.txt" not in out
    assert "Stopping: --max-requests 4 reached." in err


def test_llmtask_stops_inside_a_file(chapter, capsys):
    client = llmtask_run(chapter, "--no-cache", "--max-requests", "2")
    out, err = capsys.readouterr()
    assert len(client.requests) == 2
    assert "cap01.txt[2]:" in out and "cap01.txt[3]:" not in out
    assert "Total: 2 answers (0 from cache)" in err
