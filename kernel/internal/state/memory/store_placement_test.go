package memory

import (
	"path/filepath"
	"testing"
)

// Two sessions under separate homes share a project's facts once the host
// places the store, and lock the same directory.
func TestPlacedStoreSharesFactsAcrossHomes(t *testing.T) {
	root := t.TempDir()
	placed := func(home string) Store {
		return Options{
			UserDir:    filepath.Join(root, home),
			ProjectDir: filepath.Join(root, "memory", "projects", "p1"),
			GlobalDir:  filepath.Join(root, "memory", "global"),
		}.StoreFor(filepath.Join(root, "work"))
	}
	first, second := placed("home-a"), placed("home-b")
	if first.Dir != second.Dir || first.LockDir != filepath.Join(root, "memory", ".locks") {
		t.Fatalf("placed store = %+v", first)
	}
	if _, err := first.Save(Memory{Name: "build-command", Description: "构建命令", Type: TypeProject, Body: "npm run build"}); err != nil {
		t.Fatal(err)
	}
	facts, err := second.List()
	if err != nil {
		t.Fatal(err)
	}
	if len(facts) != 1 || facts[0].Body != "npm run build" {
		t.Fatalf("second home sees %+v", facts)
	}
	if unplaced := (Options{UserDir: filepath.Join(root, "home-a")}).StoreFor(root); unplaced.LockDir != "" {
		t.Fatalf("default store should use the user lock root: %+v", unplaced)
	}
}
