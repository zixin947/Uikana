package cli

import (
	"bufio"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"syscall"

	"uikana/kernel/internal/platform/terminal"
)

type terminalInput struct {
	Op   string `json:"op"`
	Data []byte `json:"data"`
	Cols uint16 `json:"cols"`
	Rows uint16 `json:"rows"`
}

type terminalFrame struct {
	Kind     string `json:"kind"`
	Data     []byte `json:"data,omitempty"`
	ExitCode *int   `json:"exitCode,omitempty"`
}

func desktopTerminal(args []string) int {
	flags := flag.NewFlagSet("desktop-terminal", flag.ContinueOnError)
	cols := flags.Uint("cols", 80, "终端列数")
	rows := flags.Uint("rows", 24, "终端行数")
	command := flags.String("command", "", "用户已确认的单次命令")
	if err := flags.Parse(args); err != nil || *cols < 2 || *rows < 2 || *cols > 500 || *rows > 500 {
		return 2
	}
	root, err := os.Getwd()
	if err != nil {
		return 2
	}
	shell := os.Getenv("SHELL")
	shellArgs := []string{"-l", "-i"}
	if runtime.GOOS == "windows" {
		shell = os.Getenv("ComSpec")
		shellArgs = nil
	} else if !filepath.IsAbs(shell) {
		shell = "/bin/sh"
	}
	if *command != "" {
		if runtime.GOOS == "windows" {
			shellArgs = []string{"/D", "/C", *command}
		} else {
			shellArgs = []string{"-lc", *command}
		}
	}
	manager := terminal.NewManager()
	defer manager.CloseAll()
	session, err := manager.Open(terminal.Options{
		Shell: shell, Args: shellArgs, Dir: root, Cols: uint16(*cols), Rows: uint16(*rows),
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, "启动终端失败")
		return 1
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	return streamDesktopTerminal(ctx, session)
}

func streamDesktopTerminal(ctx context.Context, session *terminal.Session) int {
	sub := session.Subscribe()
	defer sub.Cancel()
	inputs := make(chan terminalInput)
	go func() {
		defer close(inputs)
		scanner := bufio.NewScanner(os.Stdin)
		scanner.Buffer(make([]byte, 4096), 131072)
		for scanner.Scan() {
			var item terminalInput
			if json.Unmarshal(scanner.Bytes(), &item) != nil {
				continue
			}
			select {
			case <-ctx.Done():
				return
			case inputs <- item:
			}
		}
	}()
	writer := json.NewEncoder(os.Stdout)
	if writer.Encode(terminalFrame{Kind: "ready"}) != nil {
		return 1
	}
	if len(sub.Replay) > 0 && writer.Encode(terminalFrame{Kind: "data", Data: sub.Replay}) != nil {
		return 1
	}
	for {
		select {
		case <-ctx.Done():
			return 0
		case item, ok := <-inputs:
			if !ok {
				return 0
			}
			switch item.Op {
			case "input":
				_ = session.Write(item.Data)
			case "resize":
				_ = session.Resize(item.Cols, item.Rows)
			}
		case data, ok := <-sub.Output:
			if !ok {
				info := session.Info()
				if info.ExitCode == nil {
					return 1
				}
				_ = writer.Encode(terminalFrame{Kind: "exit", ExitCode: info.ExitCode})
				return 0
			}
			if writer.Encode(terminalFrame{Kind: "data", Data: data}) != nil {
				return 1
			}
		}
	}
}
