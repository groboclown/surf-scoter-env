#SPDX:MIT
"""The interactive shell's background jobs.

Each job runs in its own session (process group), so Ctrl-C at the prompt
doesn't reach it, and stopping it reaches everything it started.  Its
output is passed on line by line, each line marked with its job id (`[2] `).
"""
import contextlib
import os
import signal
import subprocess  # nosec: B404  # The user's own cmdlets, from their setup.
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import IO, TextIO

from .cmdlets import Cmdlet

# How long to wait for a job's output to finish once it has ended.
RELAY_JOIN_SECONDS = 2.0
# How long to wait for a job SIGKILL was sent to.
KILL_WAIT_SECONDS = 5.0
IS_POSIX = os.name == "posix"


class Output:
    """The shell's standard output and error, shared by its jobs' output.

    A write that fails (the terminal went away) is dropped: the shell still
    has to stop its jobs.
    """

    def __init__(self, out: TextIO | None = None, err: TextIO | None = None) -> None:
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        self._lock = threading.Lock()

    def say(self, text: str) -> None:
        """Write a line to the standard output."""
        self._write(self.out, text)

    def warn(self, text: str) -> None:
        """Write a line to the standard error."""
        self._write(self.err, text)

    def _write(self, stream: TextIO, text: str) -> None:
        with self._lock, contextlib.suppress(OSError, ValueError):
            stream.write(text + "\n")
            stream.flush()

    def relay(self, stream: IO[bytes], to_err: bool, prefix: str) -> None:
        """Pass on each line of `stream`, with `prefix`, until it ends."""
        with contextlib.suppress(OSError, ValueError):
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                (self.warn if to_err else self.say)(prefix + line)


@dataclass
class Job:
    """A background job."""

    job_id: int
    cmdlet: Cmdlet
    argv: list[str]
    proc: subprocess.Popen[bytes]
    env: dict[str, str]
    # The cmdlet's own `runs: kill`, filled in, when it has one.
    stop_argv: list[str] | None = None
    threads: list[threading.Thread] = field(default_factory=list)
    # Whether its end has been told.
    announced: bool = False

    @property
    def pid(self) -> int:
        """The job's process id."""
        return self.proc.pid

    def describe(self) -> str:
        """Its state: running, or how it ended."""
        code = self.proc.poll()
        if code is None:
            return "running"
        return exit_text(code)


def exit_text(code: int) -> str:
    """How a process with the exit code `code` ended."""
    if code < 0:
        try:
            return f"killed by {signal.Signals(-code).name}"
        except ValueError:
            return f"killed by signal {-code}"
    return f"exited {code}"


def shell_code(code: int) -> int:
    """A process's exit code as a shell gives it: 128 plus the signal that killed it."""
    return 128 - code if code < 0 else code


class JobTable:
    """The shell's background jobs, by id."""

    def __init__(self, output: Output) -> None:
        self.output = output
        self.jobs: dict[int, Job] = {}
        self._next_id = 1

    def start(self, cmdlet: Cmdlet, argv: Sequence[str], env: dict[str, str]) -> Job:
        """Start `argv` as a new job; `OSError` when it can't start."""
        proc = subprocess.Popen(  # nosec: B603  # The user's cmdlet, a list, no shell.
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            shell=False,
            start_new_session=IS_POSIX,
        )
        job = Job(self._next_id, cmdlet, list(argv), proc, env)
        self._next_id += 1
        self.output.say(f"[{job.job_id}] started {cmdlet.name} (pid {proc.pid})")
        prefix = f"[{job.job_id}] "
        for stream, to_err in ((proc.stdout, False), (proc.stderr, True)):
            if stream is None:  # pragma: no cover  # Always piped, above.
                continue
            thread = threading.Thread(
                target=self.output.relay, args=(stream, to_err, prefix), daemon=True,
            )
            thread.start()
            job.threads.append(thread)
        self.jobs[job.job_id] = job
        return job

    def poll(self) -> list[Job]:
        """Tell of each job that ended since the last time, once; the jobs told of."""
        ended: list[Job] = []
        for job in self.jobs.values():
            if job.announced or job.proc.poll() is None:
                continue
            _join(job)
            job.announced = True
            self.output.say(f"[{job.job_id}] {exit_text(job.proc.returncode)}  {job.cmdlet.name}")
            ended.append(job)
        return ended

    def prune(self) -> None:
        """Forget the jobs whose end has been told."""
        for job_id in [i for i, j in self.jobs.items() if j.announced]:
            del self.jobs[job_id]

    def stop(self, job_id: int) -> int | None:
        """Stop the job; its exit code, or None when there's no such job."""
        job = self.jobs.get(job_id)
        if job is None:
            return None
        self._stop(job)
        del self.jobs[job_id]
        return job.proc.returncode

    def stop_all(self) -> None:
        """Stop every job, the last started first: a tunnel before the environment it uses."""
        for job_id in sorted(self.jobs, reverse=True):
            self.stop(job_id)

    def _stop(self, job: Job) -> None:
        if job.proc.poll() is None:
            self.output.say(f"[{job.job_id}] stopping {job.cmdlet.name} (pid {job.pid})...")
            if job.stop_argv:
                self._run_stop_command(job)
            else:
                _signal(job, job.cmdlet.stop_signal)
            _wait(job, job.cmdlet.stop_timeout_seconds, self.output.warn)
        _join(job)
        if not job.announced:
            job.announced = True
            self.output.say(f"[{job.job_id}] {exit_text(job.proc.returncode)}  {job.cmdlet.name}")

    def _run_stop_command(self, job: Job) -> None:
        try:
            res = subprocess.run(  # nosec: B603  # The cmdlet's own `runs: kill`, a list, no shell.
                job.stop_argv or [], stdin=subprocess.DEVNULL, env=job.env, check=False, shell=False,
            )
        except OSError as err:
            self.output.warn(f"[{job.job_id}] couldn't run its `runs: kill` ({err}); signalling it instead.")
            _signal(job, job.cmdlet.stop_signal)
            return
        if res.returncode != 0:
            self.output.warn(f"[{job.job_id}] its `runs: kill` {exit_text(res.returncode)}.")


def _signal(job: Job, name: str) -> None:
    """Send the signal `SIGname` to the job's process group (on Windows, end the process)."""
    sig = getattr(signal, "SIG" + name, None)
    if not IS_POSIX or sig is None:
        # Windows has no process groups, nor most signals.
        with contextlib.suppress(OSError):
            if name == "KILL":
                job.proc.kill()
            else:
                job.proc.terminate()
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(job.pid, sig)


def _wait(job: Job, timeout_sec: float, warn: Callable[[str], None]) -> None:
    """Wait for the job to end, then SIGKILL it.

    A first Ctrl-C while waiting says so and goes on waiting (the job may be
    tearing an environment down); a second kills it.
    """
    interrupted = False
    while True:
        try:
            job.proc.wait(timeout=timeout_sec)
            return
        except subprocess.TimeoutExpired:
            warn(f"[{job.job_id}] didn't stop in {timeout_sec} seconds; killing it.")
            break
        except KeyboardInterrupt:
            if interrupted:
                warn(f"[{job.job_id}] killing it.")
                break
            interrupted = True
            warn(f"[{job.job_id}] still stopping; press Ctrl-C again to kill it now.")
    _signal(job, "KILL")
    with contextlib.suppress(subprocess.TimeoutExpired):
        job.proc.wait(timeout=KILL_WAIT_SECONDS)


def _join(job: Job) -> None:
    """Let the job's output finish (a process it left behind may hold it open)."""
    for thread in job.threads:
        thread.join(timeout=RELAY_JOIN_SECONDS)
    if not any(thread.is_alive() for thread in job.threads):
        for stream in (job.proc.stdout, job.proc.stderr):
            if stream is not None:
                stream.close()
