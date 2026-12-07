package boot

import "uikana/kernel/internal/ext/hook"

func (b *builder) resolveLiveHookSelection() error {
	binding := b.opts.Composition
	if binding.Digest == "" {
		hooks := hook.Load(hook.LoadOptions{ProjectRoot: b.root, KernelHomeDir: b.roots.Home()})
		binding.Resolved.Hooks = hook.ResolveCompositionSelection(binding.Resolved.Hooks, hooks)
	}
	return nil
}
