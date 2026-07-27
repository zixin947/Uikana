import asyncio
import json
import os
import shlex
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

import commands as commands_module
from commands import (
    CommandJobLimitReachedError,
    CommandJobWorkspaceChangedError,
    CommandManager,
    CommandRuntimeError,
    CommandUpdate,
    WorkspaceSubprocessPermissionMismatchError,
)


class EventCollector:
    def __init__(self) -> None:
        self.cursor = 0
        self.events: list[dict[str, Any]] = []

    async def publish(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.cursor += 1
        event = dict(payload)
        event["eventCursor"] = self.cursor
        self.events.append(event)
        return event


async def available() -> bool:
    return True


async def unavailable() -> bool:
    return False


def sandbox_wrapper(tmp_path: Path) -> Path:
    wrapper = tmp_path / "sandbox-exec-test"
    wrapper.write_text('#!/bin/sh\nshift 2\nexec "$@"\n', encoding="utf-8")
    wrapper.chmod(0o700)
    return wrapper


def command_manager(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    probe: Any = available,
) -> tuple[CommandManager, EventCollector]:
    monkeypatch.setattr(commands_module, "SANDBOX_EXEC", str(sandbox_wrapper(tmp_path)))
    events = EventCollector()
    manager = CommandManager(
        runtime_instance_id="runtime-test",
        runtime_epoch=1,
        publish_event=events.publish,
        probe=probe,
        runtime_temp_dir=str(tmp_path / "runtime-temp"),
    )
    return manager, events


async def collect_updates(
    updates: AsyncIterator[CommandUpdate],
) -> list[CommandUpdate]:
    return [update async for update in updates]


@pytest.mark.anyio
async def test_sandbox_probe_failure_has_no_unsandboxed_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager, _ = command_manager(tmp_path, monkeypatch, probe=unavailable)

    with pytest.raises(CommandRuntimeError) as captured:
        await collect_updates(
            manager.run_bash(
                run_id="run-1",
                conversation_id="conversation-1",
                workspace_path=str(workspace),
                command="printf should-not-run",
                cwd=None,
                run_in_background=False,
            )
        )

    assert captured.value.code == "sandbox_unavailable"
    assert manager.active_job_ids == []

    with pytest.raises(CommandRuntimeError) as preflight:
        await manager.preflight_workspace(str(workspace))
    assert preflight.value.code == "sandbox_unavailable"


@pytest.mark.anyio
async def test_bash_preflight_success_and_subprocess_permission_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager, _ = command_manager(tmp_path, monkeypatch)

    await manager.preflight_workspace(str(workspace))

    denied_wrapper = tmp_path / "sandbox-exec-denied"
    denied_wrapper.write_text(
        '#!/bin/sh\necho "Operation not permitted" >&2\nexit 1\n',
        encoding="utf-8",
    )
    denied_wrapper.chmod(0o700)
    monkeypatch.setattr(commands_module, "SANDBOX_EXEC", str(denied_wrapper))
    denied_manager = CommandManager(
        runtime_instance_id="runtime-denied",
        runtime_epoch=2,
        publish_event=EventCollector().publish,
        probe=available,
        runtime_temp_dir=str(tmp_path / "runtime-denied"),
    )

    with pytest.raises(WorkspaceSubprocessPermissionMismatchError) as captured:
        await denied_manager.preflight_workspace(str(workspace))

    assert captured.value.code == "workspace_subprocess_permission_mismatch"


def test_sandbox_profile_and_cwd_stay_inside_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    subdir = workspace / "subdir"
    subdir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    data_dir = tmp_path / "uikana-data"
    skills_root = data_dir / "extensions" / "skills"
    skills_root.mkdir(parents=True)
    monkeypatch.setenv("UIKANA_DATA_DIR", str(data_dir))
    runtime_temp = tmp_path / "runtime-temp"
    manager, _ = command_manager(tmp_path, monkeypatch)

    profile = manager._sandbox_profile(str(workspace.resolve()))

    assert "(deny default)" in profile
    assert "(allow file-read*)" not in profile.splitlines()
    assert "(allow file-read*" in profile
    assert f'(subpath "{workspace.resolve()}")' in profile
    assert f'(subpath "{runtime_temp.resolve()}")' in profile
    assert f'(subpath "{skills_root.resolve()}")' in profile
    assert '(subpath "/Users")' not in profile
    assert f'(subpath "{Path.home()}")' not in profile
    assert '(subpath "/Volumes")' not in profile
    assert '(subpath "/usr/local")' in profile
    assert '(subpath "/opt/homebrew")' in profile
    write_rule = profile[profile.index("(allow file-write*") :]
    assert '(subpath "/usr/local")' not in write_rule
    assert '(subpath "/opt/homebrew")' not in write_rule
    assert f'(subpath "{skills_root.resolve()}")' not in write_rule
    command_path = manager._command_path(str(workspace.resolve())).split(os.pathsep)
    assert "node_modules/.bin" in command_path[0]
    assert ".venv/bin" in command_path[1]
    assert command_path[2:4] == ["/opt/homebrew/bin", "/usr/local/bin"]
    command_environment = manager._command_environment(str(workspace.resolve()))
    assert command_environment["HOME"] == str(runtime_temp.resolve())
    assert command_environment["TMPDIR"] == str(runtime_temp.resolve())
    assert manager._canonical_cwd("subdir", str(workspace.resolve())) == str(
        subdir.resolve()
    )
    with pytest.raises(CommandRuntimeError, match="工作目录"):
        manager._canonical_cwd("../outside", str(workspace.resolve()))
    with pytest.raises(CommandRuntimeError, match="工作目录"):
        manager._canonical_cwd(str(outside), str(workspace.resolve()))


def test_sandbox_profile_preserves_unicode_and_escapes_special_characters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, _ = command_manager(tmp_path, monkeypatch)
    workspace = str(tmp_path / '个人介绍"quoted\\segment')

    literal = manager._sandbox_string_literal(workspace)
    profile = manager._sandbox_profile(workspace)
    read_rule = manager._file_read_rule((workspace,))

    assert "个人介绍" in literal
    assert "\\u4e2a" not in literal
    assert '\\"quoted' in literal
    assert "\\\\segment" in literal
    assert json.loads(literal) == workspace
    assert f"(subpath {literal})" in profile
    assert f"(subpath {literal})" in read_rule


@pytest.mark.anyio
async def test_foreground_success_emits_incremental_output_and_cursors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager, events = command_manager(tmp_path, monkeypatch)

    updates = await collect_updates(
        manager.run_bash(
            run_id="run-1",
            conversation_id="conversation-1",
            workspace_path=str(workspace),
            command="printf '你好'",
            cwd=None,
            run_in_background=False,
        )
    )

    payloads = [update.event for update in updates if update.event is not None]
    result = next(update.result for update in updates if update.result is not None)
    output_event = next(
        payload for payload in payloads if payload["kind"] == "command_job_output"
    )
    assert output_event["output"] == "你好"
    assert output_event["outputStartOffset"] == 0
    assert output_event["outputEndOffset"] == 2
    assert output_event["cursor"] == 2
    assert output_event["outputCursor"] == 2
    assert result["status"] == "succeeded"
    assert [event["eventCursor"] for event in events.events] == [1, 2, 3]
    status_event = events.events[-1]
    assert status_event["command"] == "printf '你好'"
    assert status_event["cwd"] == str(workspace.resolve())
    assert status_event["pid"] == status_event["processGroupId"]
    assert status_event["runInBackground"] is False
    assert status_event["runtimeInstanceId"] == "runtime-test"
    assert status_event["runtimeEpoch"] == 1


@pytest.mark.anyio
async def test_foreground_timeout_and_cancellation_kill_process_group(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager, _ = command_manager(tmp_path, monkeypatch)

    timed_out = await collect_updates(
        manager.run_bash(
            run_id="run-timeout",
            conversation_id="conversation-1",
            workspace_path=str(workspace),
            command="sleep 10",
            cwd=None,
            run_in_background=False,
            timeout_seconds=0.02,
        )
    )
    timeout_result = next(
        update.result for update in timed_out if update.result is not None
    )
    assert timeout_result["status"] == "failed"
    assert timeout_result["error"] == "命令执行超时。"
    assert manager.active_job_ids == []

    started = asyncio.Event()

    async def consume_cancelled() -> None:
        async for update in manager.run_bash(
            run_id="run-cancel",
            conversation_id="conversation-1",
            workspace_path=str(workspace),
            command="sleep 10",
            cwd=None,
            run_in_background=False,
        ):
            if update.event and update.event["kind"] == "command_job_started":
                started.set()

    task = asyncio.create_task(consume_cancelled())
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert manager.active_job_ids == []


@pytest.mark.anyio
async def test_background_limit_output_wait_and_kill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager, _ = command_manager(tmp_path, monkeypatch)
    job_ids: list[str] = []
    for index in range(3):
        updates = await collect_updates(
            manager.run_bash(
                run_id=f"run-{index}",
                conversation_id="conversation-1",
                workspace_path=str(workspace),
                command="sleep 10",
                cwd=None,
                run_in_background=True,
            )
        )
        result = next(update.result for update in updates if update.result is not None)
        job_ids.append(result["jobId"])

    with pytest.raises(CommandRuntimeError, match="最多同时运行 3 个"):
        await collect_updates(
            manager.run_bash(
                run_id="run-four",
                conversation_id="conversation-1",
                workspace_path=str(workspace),
                command="sleep 10",
                cwd=None,
                run_in_background=True,
            )
        )

    with pytest.raises(CommandJobLimitReachedError):
        await manager.rerun_background(
            request_id="request-limit",
            source_job_id="source-limit",
            run_id="run-rerun-limit",
            conversation_id="conversation-1",
            workspace_path=str(workspace),
            cwd=".",
            command="printf blocked",
        )

    for job_id in job_ids:
        killed = await manager.kill(job_id)
        assert killed["status"] == "killed"
    assert manager.active_job_ids == []

    output_updates = await collect_updates(
        manager.run_bash(
            run_id="run-output",
            conversation_id="conversation-1",
            workspace_path=str(workspace),
            command="printf background-output",
            cwd=None,
            run_in_background=True,
        )
    )
    output_job_id = next(
        update.result["jobId"] for update in output_updates if update.result is not None
    )
    waited = await manager.wait(output_job_id, timeout_seconds=2)
    output = manager.bash_output(output_job_id, cursor=0)

    assert waited["status"] == "succeeded"
    assert output["output"] == "background-output"
    assert output["cursor"] == len("background-output")
    await manager.close()


@pytest.mark.anyio
async def test_concurrent_reruns_cannot_exceed_background_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager, _ = command_manager(tmp_path, monkeypatch)
    for index in range(2):
        await collect_updates(
            manager.run_bash(
                run_id=f"run-existing-{index}",
                conversation_id="conversation-limit",
                workspace_path=str(workspace),
                command="sleep 10",
                cwd=None,
                run_in_background=True,
            )
        )

    results = await asyncio.gather(
        *(
            manager.rerun_background(
                request_id=f"request-concurrent-{index}",
                source_job_id=f"source-{index}",
                run_id=f"run-concurrent-{index}",
                conversation_id="conversation-limit",
                workspace_path=str(workspace),
                cwd=".",
                command="sleep 10",
            )
            for index in range(2)
        ),
        return_exceptions=True,
    )

    assert sum(isinstance(result, dict) for result in results) == 1
    assert (
        sum(isinstance(result, CommandJobLimitReachedError) for result in results) == 1
    )
    assert len(manager.active_job_ids) == 3
    await asyncio.gather(*(manager.kill(job_id) for job_id in manager.active_job_ids))
    await manager.close()


@pytest.mark.anyio
async def test_rerun_creates_new_job_and_adds_metadata_without_mutating_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    subdir = workspace / "subdir"
    subdir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    escape = workspace / "escape"
    escape.symlink_to(outside, target_is_directory=True)
    manager, events = command_manager(tmp_path, monkeypatch)

    source_updates = await collect_updates(
        manager.run_bash(
            run_id="run-source",
            conversation_id="conversation-1",
            workspace_path=str(workspace),
            command="printf source",
            cwd=None,
            run_in_background=False,
        )
    )
    source_result = next(
        update.result for update in source_updates if update.result is not None
    )
    source_job_id = source_result["jobId"]

    rerun = await manager.rerun_background(
        request_id="request-rerun",
        source_job_id=source_job_id,
        run_id="run-rerun",
        conversation_id="conversation-1",
        workspace_path=str(workspace),
        cwd="subdir",
        command="printf rerun",
    )
    await manager.wait(rerun["jobId"], timeout_seconds=2)

    assert rerun["jobId"] != source_job_id
    assert rerun["requestId"] == "request-rerun"
    assert rerun["rerunFromJobId"] == source_job_id
    assert manager.bash_output(source_job_id)["status"] == "succeeded"
    rerun_events = [
        event for event in events.events if event.get("jobId") == rerun["jobId"]
    ]
    assert [event["kind"] for event in rerun_events] == [
        "command_job_started",
        "command_job_output",
        "command_job_status",
    ]
    assert all(event["requestId"] == "request-rerun" for event in rerun_events)
    assert all(event["rerunFromJobId"] == source_job_id for event in rerun_events)

    for cwd in ("../outside", "escape"):
        with pytest.raises(CommandJobWorkspaceChangedError):
            await manager.rerun_background(
                request_id=f"request-{cwd}",
                source_job_id=source_job_id,
                run_id="run-rerun",
                conversation_id="conversation-1",
                workspace_path=str(workspace),
                cwd=cwd,
                command="printf blocked",
            )
    await manager.close()


@pytest.mark.anyio
async def test_real_sandbox_allows_workspace_and_denies_outside_read(
    tmp_path: Path,
) -> None:
    if not os.path.isabs(commands_module.SANDBOX_EXEC):
        pytest.skip("当前平台没有 macOS sandbox-exec。")
    if not await CommandManager._probe_sandbox():
        pytest.skip("当前 macOS sandbox-exec 只读 probe 不可用。")

    workspace = tmp_path / "个人介绍"
    workspace.mkdir()
    runtime_temp = tmp_path / "运行临时"
    runtime_temp.mkdir()
    inside = workspace / "inside.txt"
    inside.write_text("workspace-visible", encoding="utf-8")
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("outside-must-stay-secret", encoding="utf-8")
    events = EventCollector()
    manager = CommandManager(
        runtime_instance_id="runtime-real-sandbox",
        runtime_epoch=1,
        publish_event=events.publish,
        runtime_temp_dir=str(runtime_temp),
    )
    await manager.preflight_workspace(str(workspace))

    async def run(command: str) -> dict[str, Any]:
        updates = await collect_updates(
            manager.run_bash(
                run_id="run-real-sandbox",
                conversation_id="conversation-real-sandbox",
                workspace_path=str(workspace),
                command=command,
                cwd=None,
                run_in_background=False,
            )
        )
        result = next(update.result for update in updates if update.result is not None)
        return result

    inside_result = await run("/bin/cat inside.txt")
    outside_result = await run(f"/bin/cat {shlex.quote(str(outside))}")
    inside_artifact = workspace / "inside-result.pptx"
    outside_artifact = tmp_path / "outside-result.pptx"
    inside_write_result = await run(
        f"printf workspace-result > {shlex.quote(str(inside_artifact))}"
    )
    outside_write_result = await run(
        f"printf blocked-result > {shlex.quote(str(outside_artifact))}"
    )
    shell_result = await run("printf normal-shell")
    tool_results: dict[str, dict[str, Any]] = {}
    tool_paths = {
        "npm": Path("/usr/local/bin/npm"),
        "git": Path("/opt/homebrew/bin/git"),
        "python3": Path("/opt/homebrew/bin/python3"),
        "uv": Path("/opt/homebrew/bin/uv"),
    }
    for tool, tool_path in tool_paths.items():
        if tool_path.exists():
            tool_results[tool] = await run(f"{tool} --version")
    await manager.close()

    assert inside_result["status"] == "succeeded"
    assert inside_result["output"] == "workspace-visible"
    assert outside_result["status"] == "failed"
    assert "outside-must-stay-secret" not in outside_result["output"]
    assert inside_write_result["status"] == "succeeded"
    assert inside_artifact.read_text(encoding="utf-8") == "workspace-result"
    assert outside_write_result["status"] == "failed"
    assert not outside_artifact.exists()
    assert shell_result["status"] == "succeeded"
    assert shell_result["output"] == "normal-shell"
    assert tool_results
    for tool, result in tool_results.items():
        assert result["status"] == "succeeded", f"{tool}: {result['output']}"
