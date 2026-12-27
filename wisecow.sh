#!/usr/bin/env bash

SRVPORT="${SRVPORT:-4499}"
RSPFILE="response"

rm -f "$RSPFILE"
mkfifo "$RSPFILE" || {
	echo "Failed to create FIFO $RSPFILE" >&2
	exit 1
}

cleanup() {
	rm -f "$RSPFILE"
	exit 0
}
trap cleanup INT TERM

get_api() {
	local first=1
	local line
	while IFS= read -r line; do
		line="${line%$'\r'}"
		if [ "$first" -eq 1 ]; then
			echo "$line"
			first=0
		fi
		[ -z "$line" ] && break
	done
}

handleRequest() {
	# 1) Process request line and drain remaining headers to prevent nc SIGPIPE
	get_api
	mod="$(fortune 2>/dev/null || echo 'Stay curious!')"
	body="<pre>$(cowsay "$mod")</pre>"$'\n'
	content_length="$(printf '%s' "$body" | wc -c)"

	{
		printf 'HTTP/1.1 200 OK\r\n'
		printf 'Content-Type: text/html; charset=utf-8\r\n'
		printf 'Content-Length: %s\r\n' "$content_length"
		printf 'Connection: close\r\n'
		printf '\r\n'
		printf '%s' "$body"
	} > "$RSPFILE"
}

prerequisites() {
	command -v cowsay >/dev/null 2>&1 &&
		command -v fortune >/dev/null 2>&1 || {
			echo "Install prerequisites."
			exit 1
		}
}

main() {
	prerequisites
	echo "Wisdom served on port=$SRVPORT..."

	while true; do
		cat "$RSPFILE" | nc -lN "$SRVPORT" | handleRequest
		sleep 0.01
	done
}

main
