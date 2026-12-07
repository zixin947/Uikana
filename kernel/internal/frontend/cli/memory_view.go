package cli

import (
	"time"

	"uikana/kernel/internal/session/control"
	"uikana/kernel/internal/state/memory"
)

func renderMemory(width int, set *memory.Set) string {
	return viewProtectLines(control.RenderMemorySummary(set, time.Now().UTC()), width)
}
