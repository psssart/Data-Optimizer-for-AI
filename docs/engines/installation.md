# Engine installation (`dataopt.core.engines.installer`)

`EngineInstaller` builds an engine's environment with uv (`DATAOPT_UV`, else the `uv`
PyPI package's binary, else `uv` on `PATH`):

```
<data dir>/engines/<id>/
  venv/          uv venv --relocatable --managed-python, Python from the spec (3.12): always
                 uv's own CPython in <data dir>/python, never one installed on the machine
  models/        filled by the worker's `prepare`
  install.json   source, torch backend, `uv pip freeze`, models_prepared / models_error
  size.json      last measured size, stamped with the mtimes of venv/, models/, install.json
  .lock          held during install / uninstall (stale locks of dead processes are taken over; checked with `OpenProcess` on Windows)
<data dir>/engines/.uv-cache/   uv's cache for all engine installs (`DATAOPT_UV_CACHE_DIR` overrides)
```

uv hardlinks installed files to its cache. With the user's global uv cache, an engine's files
would be shared with it, so deleting the engine would free little. The private cache is shared
only between engines, so removing an engine and then the cache files nobody else links to frees
about the engine's size. Engines installed before the private cache keep their links to the
global one until reinstalled. Installs set `UV_LINK_MODE=hardlink`, so macOS (where uv would
otherwise clone) counts the same way as Linux and Windows.

**Size.** `EngineStatus.size` carries a rough `estimate` (and `estimate_gpu` for engines that can
add CUDA PyTorch) from the spec, shown before install. These are Linux x86-64 measurements:

| Engine | CPU | With NVIDIA GPU |
|---|---|---|
| Docling | 2.5 GB | 7.4 GB |
| MinerU | 4.0 GB | 9.3 GB |
| Marker | 2.4 GB | — |

The CUDA stack (CUDA PyTorch, `nvidia-*` wheels, Triton) is about 5 GB of that. Windows figures
are still to come. Once installed, `measured` is the size of `<data dir>/engines/<id>/`, each
hardlinked file counted once and symlinks not followed (`engines/size.py`). The walk takes a few
seconds for a large install, so the result is kept in `size.json`. A probed status measures if
the stamp moved, and a quick status (`probe=false`) only reads `size.json`. Engines not installed
by the application (`DATAOPT_ENGINE_<ID>_PYTHON`, development) get no measured size.

1. Create `venv.partial-*`, `uv pip install` the adapter: from the source checkout
   (editable SDK + adapter) or, when `DATAOPT_ENGINE_WHEELS` is set, from that wheel directory
   (packaged app). Engines that use PyTorch get `--torch-backend` (`auto` lets uv pick the CUDA
   build from the driver; `cpu`, `cu118` … `cu130` force one). Engines with a `cuda_extra`
   (MinerU) get it, and with it PyTorch, when `nvidia-smi` reports an NVIDIA GPU with at least
   4 GB (`auto`, the default) or a CUDA backend is forced; `cpu` leaves it out. The installer
   prints what it found, and the install record keeps the extras and the GPU.
2. Start the worker from the new environment and ask for `get_info`. Only if that works does
   it replace `venv/`, so a failed, broken or cancelled install leaves the previous one working.
   This catches builds that install but crash: on a WSL machine (driver 621.47), uv 0.13's
   `auto` picked PyTorch `cu132` wheels that segfault in `torch.cuda.is_available()`; `cu130`
   works. The same machine had a stray Linux NVIDIA user-space driver (apt
   `libnvidia-compute-580`, pulled in by `nvidia-cuda-toolkit`) next to WSL's: WSL's `libcuda`
   then loads the wrong `libnvidia-ptxjitcompiler`, and CUDA runtimes newer than the driver's
   JIT (13.5) segfault in `cudaGetDeviceCount`. Under WSL only the Windows driver's libraries
   (`/usr/lib/wsl/lib`) should be present.
   For environments with PyTorch the installer then asks a CUDA build for the GPU in a process
   of its own (the worker starts without touching CUDA); a crash fails the install, keeps the
   previous environment and, under WSL, names the stray driver library. A CUDA build that
   simply finds no GPU is kept, and the engine runs on the CPU.
   Both checks (the worker's info and the CUDA probe) can be cancelled, print a "still waiting"
   line every minute and get 15 minutes each: the first start loads gigabytes of new files, and
   an antivirus (Windows Defender, Avast) may hold each one while it scans it. A check that runs
   out of time keeps the install with a note that it is unchecked: failing would delete the
   files, and the next try would be just as slow.
3. Run `prepare`. A model download failure keeps the install and is recorded in
   `models_error`; `dataopt engines prepare <id>` retries.

Uninstall removes the directory (optionally keeping `models/`), then prunes the private uv
cache: an unpacked wheel (`.uv-cache/archive-v0/<entry>/`) is deleted when none of its files is
linked from anywhere else (`nlink` 1). uv simply unpacks a pruned wheel again on the next
install. Pruning is skipped while any engine's `.lock` is live, since uv may be about to link
from an entry nothing links to yet, and never touches a cache set with `DATAOPT_UV_CACHE_DIR`
(it may be the user's own). Cancellation kills uv's process group or cancels `prepare`.

**Delete from the app.** Conversion Settings shows a delete button for engines the application
installed (`location.source == "managed"`). The confirm dialog first asks
`GET /engines/{id}/removal` for the space freed: a file counts when all of its links are in the
engine's directory or in cache entries only that engine uses (on Windows `st_nlink` comes from
`os.stat`, as `DirEntry.stat` reports 0). Deletion is refused (409 `engine_busy`, and `blocked`
in the preview) while the engine is installing or downloading models, or while a queued or
running job uses it as its engine or a fallback. `DELETE /engines/{id}` then uninstalls, drops
the engine from the fallbacks and, if it was the default, makes the first other installed
engine the default (or none), reporting `default_changed` so the form follows.
