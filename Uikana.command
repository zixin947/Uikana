#!/bin/zsh

ROOT_DIR="${0:A:h}"
cd "$ROOT_DIR" || exit 1

./uikana toggle
result=$?

print
./uikana status || true
print
read -r "REPLY?按回车键关闭窗口..."

exit $result
