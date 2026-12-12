"""Transparent stdio pass-through used by AC-28.

Usage: python stdio_tap.py <stdout_copy> <stderr_copy> -- <server command...>
Forwards stdin to the server, copies the server's stdout to our stdout and to <stdout_copy>,
and writes the server's stderr to <stderr_copy>. The MCP client talks to the real server through it.
"""

import subprocess
import sys
import threading


def main() -> int:
    split = sys.argv.index("--")
    stdout_copy, stderr_copy = sys.argv[1:split]
    command = sys.argv[split + 1 :]
    with open(stderr_copy, "wb") as err, open(stdout_copy, "wb") as out_copy:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err)

        def pump_in() -> None:
            for chunk in iter(lambda: sys.stdin.buffer.read1(65536), b""):
                proc.stdin.write(chunk)
                proc.stdin.flush()
            proc.stdin.close()

        threading.Thread(target=pump_in, daemon=True).start()
        for chunk in iter(lambda: proc.stdout.read1(65536), b""):
            out_copy.write(chunk)
            out_copy.flush()
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        return proc.wait()


if __name__ == "__main__":
    sys.exit(main())
