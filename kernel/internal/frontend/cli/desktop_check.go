package cli

import (
	"errors"
	"flag"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"

	"uikana/kernel/internal/safety/sandbox"
)

// desktopCheck runs a user-selected acceptance command inside the managed checkout.
func desktopCheck(args []string) int {
	flags := flag.NewFlagSet("desktop-check", flag.ContinueOnError)
	private := flags.String("private", "", "application data path to keep private")
	if err := flags.Parse(args); err != nil || flags.NArg() == 0 || !filepath.IsAbs(*private) {
		fmt.Fprintln(os.Stderr, "验收命令或数据目录无效。")
		return 2
	}
	root, err := os.Getwd()
	if err != nil {
		fmt.Fprintln(os.Stderr, "验收工作树当前不可读取。")
		return 2
	}
	root, err = filepath.EvalSymlinks(root)
	if err != nil {
		fmt.Fprintln(os.Stderr, "验收工作树当前不可读取。")
		return 2
	}
	temp, err := os.MkdirTemp("", "uikana-acceptance-")
	if err != nil {
		fmt.Fprintln(os.Stderr, "无法创建验收临时目录。")
		return 2
	}
	defer os.RemoveAll(temp)
	temp, err = filepath.EvalSymlinks(temp)
	if err != nil {
		fmt.Fprintln(os.Stderr, "无法读取验收临时目录。")
		return 2
	}
	roots := []string{root, temp}
	command := flags.Args()
	path, err := exec.LookPath(command[0])
	if err != nil {
		fmt.Fprintln(os.Stderr, "验收程序未找到。")
		return 127
	}
	command[0] = path
	probe := sandbox.PrepareArgs(sandbox.Spec{
		Mode:            "enforce",
		WriteRoots:      roots,
		Pins:            sandbox.PinWriteRoots(roots),
		ForbidReadRoots: []string{*private},
		MinimalWrites:   true,
		DirectWrites:    true,
	}, command, temp)
	if !probe.Wrapped {
		fmt.Fprintln(os.Stderr, "系统无法隔离验收命令。")
		return 126
	}
	cmd := exec.Command(probe.Argv[0], probe.Argv[1:]...)
	cmd.Dir = root
	cmd.Env = append(os.Environ(), probe.EnvOverrides...)
	cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	if err := cmd.Run(); err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			return exit.ExitCode()
		}
		fmt.Fprintln(os.Stderr, "无法运行验收命令。")
		return 126
	}
	return 0
}
