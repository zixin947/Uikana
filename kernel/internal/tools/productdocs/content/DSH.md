---
owner: @uikana-maintainers
backup: @uikana-maintainers
status: active
reviewed: 2026-10-17
---

# Using Kernel from DeepSeek Harness

<a href="./ACP.md">ACP</a>
&nbsp;·&nbsp;
<a href="https://github.com/deepseek-ai/deepseek-harness/tree/main/packages/subagent/subagent-acp">DSH subagent-acp</a>
&nbsp;·&nbsp;
<a href="https://github.com/zixin947/Uikana">Kernel website</a>

## Purpose

DeepSeek Harness (`dsh`) can delegate a task to any Agent Client Protocol agent through its `subagent-acp` provider. Kernel speaks ACP with `uikana-kernel acp`, so a Harness agent can hand work to Kernel as a subagent with no code on either side, only configuration.

Verified against `dsh` 0.2.1-rc.2 and `@deepseek-ai/dsh-subagent-acp` 0.2.1-rc.2, with a real DeepSeek model in the Kernel child.

## Preconditions

1. Kernel MUST be installed on the machine that runs `dsh`, and its model provider MUST be set up there: run `uikana-kernel setup` once.
2. `uikana-kernel` MUST be reachable by the command you configure (an absolute path is the safest).
3. The provider key MUST live in Kernel's own home (`<Kernel home>/.env`, see [CONFIG_PATHS](./CONFIG_PATHS.md)). Kernel does not read provider keys from environment variables, so the `env` block of the Harness row cannot supply one.
4. The provider package version MUST equal the `dsh` version (`dsh --version`). Name it exactly: the `latest` tag points at an old `0.0.1-rc.1` and `next` may resolve to an older pre-release, and `dsh` refuses both as incompatible.

## Steps

1. Install the provider into the Harness profile you use:

```sh
dsh plugin --profile <profile> add @deepseek-ai/dsh-subagent-acp@<dsh version>
```

2. Add two rows to that profile's `cordis.patch.yml` (or `$DSH_HOME/cordis.patch.yml`):

```yaml
- insert:
    - id: subagent-acp
      name: '@deepseek-ai/dsh-subagent-acp'
      config:
        providerName: kernel
        command: kernel
        args: ['acp']
        permission: reject
    - id: tool-subagent-kernel
      name: '@deepseek-ai/dsh-tool-subagent'
      config:
        provider: kernel
        toolName: kernel
        maxDepth: provider-managed
```

3. Start `dsh`. The model now has a `uikana-kernel` tool that takes a `prompt`, a short `description` and an optional `cwd`.

`maxDepth: provider-managed` is required: the provider cannot enforce a depth cap in the child, and `dsh` refuses to load the tool row without it.

## 配置来源

按上文指定本地构建的可执行程序和 ACP 参数。

## After installing: switch it on

An installed plugin starts **off**. Open its page in the DSH Web UI and turn its switch on.

- The switch and both components (the provider and the `uikana-kernel` tool) must read Running.
- Turning the switch on in a running `dsh web` is enough: the next new session has the `uikana-kernel` tool (observed on `dsh` 0.2.1-rc.2, 2026-10-18). Restart `dsh` only if it is still missing.
- While it is off the model has no `uikana-kernel` tool and may run `uikana-kernel -p` in its own shell instead.
- That looks like a delegation and is not one: there is no subagent, no `uikana-kernel` tool call, and no permission policy applies.

## Configuration reference

| Key | Where | Meaning |
| --- | --- | --- |
| `command`, `args` | `subagent-acp` | What `dsh` spawns for every run. `['acp', '--model', '<name>']` selects the child model; `['acp', '--preset', 'delivery']` selects the execution setting. |
| `cwd` | `subagent-acp` | Child workspace. Omitted: the delegating session's working directory. |
| `permission` | `subagent-acp` | `reject` (default) or `allow`. See the next section. |
| `env` | `subagent-acp` | Extra child environment, layered over a credential-scrubbed copy of the parent's. Use it for `KERNEL_HOME` when the child should use a different home. |
| `maxDepth` | `tool-subagent` | MUST be `provider-managed`. |

## Permission policy

`dsh` never shows the child's permission cards to a person. The `permission` key answers every `session/request_permission` automatically:

| Policy | Effect on Kernel |
| --- | --- |
| `reject` | `dsh` answers `cancelled`. Kernel treats it as a refusal: the tool call fails with "blocked by permission policy", the model is told the call was declined, and the turn goes on. Writes and shell commands that need approval do not run. |
| `allow` | `dsh` selects the first `allow_once` or `allow_always` option of every request. Every approval card Kernel raises is accepted without a person looking at it. |

Choosing `allow` MUST be a deliberate decision to let the Harness agent, and whoever steers it, run whatever Kernel's tools can do in that workspace. It answers approval cards only; Kernel's sandbox is configured separately in Kernel.

1. Use `reject` for read-only research and review tasks.
2. Use `allow` only for a task you would approve wholesale, in a workspace you can discard or restore, and set `cwd` to that workspace.

## What the parent sees

| Event | Parent receives |
| --- | --- |
| Child answers | The child's final message text, as the closing message of a finished background subagent. |
| Child turn pauses as unverified (files written, no verification command ran) | The same final text, ending in a host-written `[paused] Not verified, …` line. The turn itself ends normally. |
| Child turn fails (model endpoint down, provider refusal) | A failed subagent with category `transport`. `dsh` does not put the child's error message into the parent model's view. |
| Parent cancels | The child is sent `session/cancel`, the turn ends as `cancelled`, and the process is reaped. |

## Limits

1. One fresh `uikana-kernel acp` process per delegation; nothing from the parent conversation crosses, only the prompt text and the workspace path.
2. The child accepts no follow-up messages.
3. Only message text crosses back. The child's reasoning, tool traffic and plans stay in its own session.
4. `dsh` advertises no filesystem or terminal client capability, so Kernel reads and writes the workspace directly.
5. The child pays for its own context; its tokens do not enter the parent conversation.
6. An install without credentials fails `session/new` with the ACP "Authentication required" error (`-32000`), which `dsh` reports as a failed start.
