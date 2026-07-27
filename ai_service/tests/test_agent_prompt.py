from agent_prompt import build_agent_system_prompt, prompt_debug_sections
from schemas import ChatStreamInternalIn


def request(**overrides: object) -> ChatStreamInternalIn:
    payload: dict[str, object] = {
        "apiKey": "secret",
        "baseUrl": "https://provider.test/v1",
        "model": "test-model",
        "temperature": 0,
        "messages": [{"role": "user", "content": "检查工作区"}],
        "conversationId": "conv-1",
        "runId": "run-1",
        "workspacePath": "/tmp/workspace",
        "workspacePlatform": "macos",
        "toolApprovalMode": "ask",
    }
    payload.update(overrides)
    return ChatStreamInternalIn.model_validate(payload)


def test_prompt_is_layered_for_workspace_agent() -> None:
    prompt = build_agent_system_prompt(request())
    assert "执行协议" in prompt
    assert "工具使用规范" in prompt
    assert "回复完整性" in prompt
    assert "完成标准" in prompt
    assert "当前工作区" in prompt
    assert "当前模式：执行" in prompt
    assert "不得声称已经读取、创建、修改文件" not in prompt
    assert "绝对不要向用户输出内部工具协议" in prompt
    assert "不要用 head、tail、sed 等方式截断命令输出" in prompt
    assert "一旦说出“现在测试”" in prompt
    assert "安装说明 URL" in prompt
    assert "命令退出码为 0 只表示命令执行成功" in prompt
    assert "write_file、edit_file 的 path 参数必须是相对当前工作区的路径" in prompt
    assert "仅在 bash 的脚本参数中使用工作区绝对路径" in prompt
    assert "最终文件必须位于当前工作区" in prompt
    assert "未完成：无" in prompt
    assert "最终回复不得展示工具状态" in prompt


def test_prompt_for_unbound_session_forbids_local_claims() -> None:
    prompt = build_agent_system_prompt(
        request(workspacePath=None, runId=None, toolApprovalMode=None)
    )
    assert "无工作区协议" in prompt
    assert "不得声称已经读取、创建、修改文件" in prompt
    assert "所有文件和命令操作默认限定" not in prompt


def test_prompt_mode_and_debug_sections_are_dynamic() -> None:
    prompt = build_agent_system_prompt(
        request(
            collaborationMode="goal",
            goalText="完成并验证测试",
        )
    )
    assert "当前模式：目标" in prompt
    assert "完成并验证测试" in prompt
    assert prompt_debug_sections(request())["workspace"] is True
