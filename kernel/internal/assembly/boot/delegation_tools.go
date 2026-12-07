package boot

import (
	"uikana/kernel/internal/contract/tool"
	"uikana/kernel/internal/runtime/delegation"
)

func addDelegationTools(reg *tool.Registry, runner *delegation.Runner, store *delegation.SubagentStore, root string) {
	reg.Add(delegation.NewSpawner(runner))
	reg.Add(delegation.NewSubagentResultTool(store, root))
}
