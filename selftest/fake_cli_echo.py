"""A CLI that reads its prompt on stdin. It prints what it saw: argv, the working directory and the stdin text. With FAKE_TREE=<marker> it first
starts a grandchild that writes <marker> after 3 seconds and then hangs itself (a .cmd wrapper that starts the real program as a child)."""
import os
import subprocess
import sys
import time

if os.environ.get("FAKE_TREE"):
    subprocess.Popen([sys.executable, "-c", "import time, pathlib, sys; time.sleep(3); pathlib.Path(sys.argv[1]).write_text('alive')", os.environ["FAKE_TREE"]])
    sys.stdin.read()
    time.sleep(60)
print("ARGV=" + "|".join(sys.argv[1:]))
print("CWD=" + os.getcwd())
print("STDIN=" + sys.stdin.read())
