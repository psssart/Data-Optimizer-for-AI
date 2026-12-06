# Rotating Log Files Without Losing Lines

A long-running service that writes to a single log file will eventually fill the disk. Rotation moves the current file aside and starts a new one. Done naively, it loses the lines written while the file is being moved. This note shows a safe pattern in Python and the matching shell configuration.

## The Problem

Most programs open the log file once with `open(path, "a")` and keep the handle. If another process renames the file, the program keeps writing to the renamed file, because the handle refers to the file and not to its name. If the other process deletes the file instead, the lines go nowhere visible until the program closes the handle.

## Reopening on a Signal

The usual fix is to let the program reopen its log when asked. In Python the handler only sets a flag; the write path checks it:

```python
import signal

class ReopeningLog:
    def __init__(self, path: str) -> None:
        self.path = path
        self.handle = open(path, "a", encoding="utf-8")
        self.reopen = False
        signal.signal(signal.SIGHUP, self._on_hup)

    def _on_hup(self, signum, frame) -> None:
        self.reopen = True

    def write(self, line: str) -> None:
        if self.reopen:
            self.handle.close()
            self.handle = open(self.path, "a", encoding="utf-8")
            self.reopen = False
        self.handle.write(line + "\n")
        self.handle.flush()
```

Setting a flag rather than reopening inside the handler avoids closing the file in the middle of a write.

## Rotating From Outside

The rotation itself is then three steps: rename, signal, compress. A shell version for a service whose process id is stored in a file:

```bash
#!/bin/sh
set -eu
LOG=/var/log/inventory/service.log
PID=$(cat /run/inventory.pid)

mv "$LOG" "$LOG.1"
kill -HUP "$PID"
sleep 1
gzip -f "$LOG.1"
```

The pause before `gzip` gives the service time to finish lines it had already started on the old file.

## Configuration

The same policy expressed as a configuration file, with sizes and counts kept in one place:

```json
{
  "path": "/var/log/inventory/service.log",
  "max_bytes": 10485760,
  "keep": 7,
  "compress": true,
  "signal": "HUP"
}
```

With `max_bytes` set to 10 MiB and `keep` set to 7, the logs never use more than about 80 MiB before compression.

## Checklist

- The program must reopen its log on `SIGHUP`, not only at start.
- Rotate by renaming, never by copying and truncating.
- Compress only after the program has let go of the old file.
- Test rotation under load: write 1000 lines per second and count them afterwards.
