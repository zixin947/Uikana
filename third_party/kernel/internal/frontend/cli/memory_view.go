package cli

import (
	"time"

	"kernel/internal/session/control"
	"kernel/internal/state/memory"
)

func renderMemory(width int, set *memory.Set) string {
	return viewProtectLines(control.RenderMemorySummary(set, time.Now().UTC()), width)
}
