"""The workbench owns the only writer. EOF also covers an ungraceful exit."""
import os
import select
import signal
import subprocess
import sys


def supervise(command):
    os.umask(0o077)
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN | select.POLLHUP)
    # Do not use preexec_fn or bind the lifetime to a short-lived HTTP thread.
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        fd = os.pidfd_open(child.pid)
        try:
            poll.register(fd, select.POLLIN)
            poll.poll()
        finally:
            os.close(fd)
    finally:
        # The unreaped child reserves the group id until cleanup completes.
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    return child.returncode


if __name__ == "__main__":
    sys.exit(supervise(sys.argv[1:]))
