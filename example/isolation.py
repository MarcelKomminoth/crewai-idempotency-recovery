"""Runtime isolation for the local Windows demonstration."""
import ctypes
import os
from pathlib import Path
import stat
import sys

FLAGS = dict(CREWAI_DISABLE_TELEMETRY="true", OTEL_SDK_DISABLED="true",
             CREWAI_TRACING_ENABLED="false", CREWAI_DISABLE_VERSION_CHECK="true",
             PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1", NO_COLOR="1")


def environment(folder):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR")}
    env.update(FLAGS, PROCESSOR_ARCHITECTURE="AMD64", CREWAI_STORAGE_DIR="receipt-demo")
    for key in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP",
                "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        env[key] = str(folder)
    return env


def protect(journal):
    home, source = Path.cwd(), Path(__file__).parent
    assert sys.flags.isolated and sys.dont_write_bytecode
    assert all(os.environ[k] == v for k, v in FLAGS.items())
    assert journal.stat().st_nlink == 1 and journal.resolve() == journal

    def audit(event, args):
        if event.startswith("socket.") and event not in ("socket.__new__", "socket.gethostname"):
            # Windows asyncio may create a private wake-up pair on loopback.
            if event in ("socket.bind", "socket.connect") and args[1][0] in ("127.0.0.1", "::1"):
                f = sys._getframe(1)
                while f:
                    if f.f_globals.get("__name__") == "socket" and f.f_code.co_name in (
                            "_fallback_socketpair", "socketpair"):
                        return
                    f = f.f_back
            raise PermissionError(event)
        if event.startswith(("subprocess.", "os.system", "os.startfile", "os.spawn",
                             "os.exec", "os.symlink", "os.link", "winreg.Set", "winreg.Delete")):
            raise PermissionError(event)
        if event not in ("open", "sqlite3.connect", "os.mkdir", "os.remove", "os.rename",
                         "os.rmdir", "os.chmod", "os.truncate", "os.chdir"):
            return
        for arg in args[:2 if event == "os.rename" else 1]:
            if isinstance(arg, int) or arg in ("nul", "NUL", ":memory:"):
                continue
            if event == "sqlite3.connect" and arg == journal.as_uri() + "?mode=rw":
                continue
            p = Path(os.path.abspath(os.fsdecode(arg)))
            write = event != "open" or args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT |
                                                os.O_TRUNC | os.O_APPEND)
            library = (p.is_relative_to(sys.prefix) or (p.is_relative_to(sys.base_prefix)
                       and not p.is_relative_to(Path(sys.base_prefix) / "Lib/site-packages")))
            if p.name.lower() == ".env" or not (
                p == journal or p.is_relative_to(home) or
                (not write and (library or (p.parent == source and p.suffix == ".py")))
            ):
                raise PermissionError("Access outside demo")
            if write:
                for q in (p, *p.parents):
                    if os.path.lexists(q) and os.lstat(q).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        raise PermissionError("Redirected path")

    sys.addaudithook(audit)

    def local_app_data(hwnd, csidl, token, options, buf):
        if csidl != 28 or hwnd or token or options:
            raise PermissionError("Unexpected system folder")
        buf.value = str(home)
        return 0
    ctypes.windll.shell32.SHGetFolderPathW = local_app_data
