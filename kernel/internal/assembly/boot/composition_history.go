package boot

import (
	"context"
	"encoding/json"
	"fmt"

	"uikana/kernel/internal/contract/agentcomposition"
	"uikana/kernel/internal/contract/config"
	"uikana/kernel/internal/contract/tool"
	"uikana/kernel/internal/runtime/agent"
	"uikana/kernel/internal/session/control"
	"uikana/kernel/internal/state/sessionstore"
)

// BuildCompositionHistory opens history without discovering or starting any module.
func BuildCompositionHistory(opts Options, cause error) *BuildResult {
	reg := tool.NewRegistry()
	prompt := ""
	if opts.Composition != nil {
		prompt = opts.Composition.SystemPrompt
	}
	sess := sessionstore.NewSession(prompt)
	sess.BindComposition(opts.Composition)
	exec := agent.New(nil, reg, sess, agent.Options{CheckTargetAccess: denyCompositionHistoryAccess}, opts.Sink)
	ctrl := control.New(control.Options{Executor: exec, Runner: exec, Registry: reg, Sink: opts.Sink, WorkspaceRoot: opts.WorkspaceRoot, SessionDir: opts.SessionDir, ModelRef: opts.Model})
	home := opts.Home
	if home == "" {
		home = config.KernelHomeDir()
	}
	ctrl.ConfigureCompositions(home, nil)
	ctrl.BlockCompositionExecution(fmt.Errorf("%w: %w", agentcomposition.ErrUnavailable, cause))
	return &BuildResult{Controller: ctrl}
}

func denyCompositionHistoryAccess(context.Context, tool.Tool, json.RawMessage) error {
	return agentcomposition.ErrUnavailable
}
