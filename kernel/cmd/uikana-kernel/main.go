// Command uikana-kernel is a config- and plugin-driven coding agent CLI.
package main

import (
	"os"
	"runtime/debug"

	"uikana/kernel/internal/base/netdns"
	"uikana/kernel/internal/contract/config"
	"uikana/kernel/internal/contract/provider"
	"uikana/kernel/internal/frontend/cli"
	"uikana/kernel/internal/platform/crashreport"

	// Blank imports wire compile-time built-ins into their registries.
	_ "uikana/kernel/internal/model/anthropic"
	_ "uikana/kernel/internal/model/gemini"
	_ "uikana/kernel/internal/model/openai"
	_ "uikana/kernel/internal/model/responses"
	_ "uikana/kernel/internal/tools/builtin"
)

// Build identity injected via -ldflags (see Makefile). version remains the
// single-line contract for `uikana-kernel --version`; gitCommit/buildTimeUTC feed
// `uikana-kernel version --verbose` / `--json` without embedding config paths.
var (
	version      = "dev"
	gitCommit    = ""
	buildTimeUTC = ""
)

// runCLI is the CLI entry; tests may stub it. Production routes through
// RunWithBuildInfo so ldflags metadata is available to version --verbose/--json.
var runCLI = func(args []string, buildVersion string) int {
	return cli.RunWithBuildInfo(args, cli.BuildInfo{
		Version:      buildVersion,
		GitCommit:    gitCommit,
		BuildTimeUTC: buildTimeUTC,
	})
}

// Name resolution before anything opens a socket. A CGO-free build cannot read a
// system whose DNS servers live outside a file — there is no `/etc/resolv.conf`
// to read and no cgo resolver in a static binary. A host is what reads a
// process's surroundings, so it parses them and hands them in; absent, this does
// nothing.
func init() {
	netdns.Install(netdns.Parse(os.Getenv(netdns.EnvVar)))
}

func main() {
	provider.SetClientVersion(version)
	os.Exit(runWithCrashCapture(os.Args[1:], version))
}

func runWithCrashCapture(args []string, buildVersion string) (exitCode int) {
	home := config.KernelHomeDir()
	crashreport.CaptureFatalDumps(home, buildVersion)
	releaseFatalOutput := crashreport.InstallFatalOutput(home)
	defer func() {
		// A panic recovered here is already reported, so the runtime's copy of
		// the re-raise must not queue a second one.
		releaseFatalOutput()
		if recovered := recover(); recovered != nil {
			_ = crashreport.CapturePanic(home, buildVersion, recovered, debug.Stack())
			panic(recovered)
		}
	}()
	return runCLI(args, buildVersion)
}
