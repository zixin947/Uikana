package remote

import "uikana/kernel/internal/contract/config"

// defaultManagedKnownHosts is the Kernel-managed known_hosts path. It is a
// thin indirection over config so tests can leave HostKeyPolicy.ManagedPath
// empty and still get an isolated file under KERNEL_HOME.
func defaultManagedKnownHosts() string {
	return config.RemoteKnownHostsPath()
}
