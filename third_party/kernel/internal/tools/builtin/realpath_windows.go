//go:build windows

package builtin

import "kernel/internal/base/fileutil"

const pathSeparators = `/\`

func resolveExisting(p string) (string, error) { return fileutil.ResolveExistingPath(p) }
