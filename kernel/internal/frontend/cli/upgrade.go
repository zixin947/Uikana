package cli

import (
	"fmt"
	"os"
)

func upgradeCommand() int {
	fmt.Fprintln(os.Stderr, "Uikana 内核随应用更新。源码环境请运行 npm run build:kernel。")
	return 1
}
