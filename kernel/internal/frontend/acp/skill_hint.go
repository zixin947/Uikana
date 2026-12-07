package acp

import (
	"strings"

	"uikana/kernel/internal/ext/skill"
)

func skillInputHint(sk skill.Skill) string {
	if hint := strings.TrimSpace(sk.ArgumentHint); hint != "" {
		return hint
	}
	return "instructions"
}
