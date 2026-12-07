//go:build windows

package builtin

import "uikana/kernel/internal/base/fileutil"

const pathSeparators = `/\`

func resolveExisting(p string) (string, error) { return fileutil.ResolveExistingPath(p) }
