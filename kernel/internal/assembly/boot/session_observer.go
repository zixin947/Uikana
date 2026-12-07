package boot

import (
	"uikana/kernel/internal/state/history"
	"uikana/kernel/internal/state/sessionstore"
)

func newObservedSession(systemPrompt string) *sessionstore.Session {
	session := sessionstore.NewSession(systemPrompt)
	session.SetPersistObserver(history.PersistObserver())
	return session
}
