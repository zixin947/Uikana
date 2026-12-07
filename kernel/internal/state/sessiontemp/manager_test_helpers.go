package sessiontemp

import "uikana/kernel/internal/base/filelock"

func tryLockForTest(path string) (func(), error) {
	return filelock.Acquire(nilContext(), path)
}
