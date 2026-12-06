package boot

import (
	"kernel/internal/state/history"
	"kernel/internal/state/sessionstore"
)

func newObservedSession(systemPrompt string) *sessionstore.Session {
	session := sessionstore.NewSession(systemPrompt)
	session.SetPersistObserver(history.PersistObserver())
	return session
}
