"""Quiet sign-in entry point; --open also reveals the existing native workspace."""
import argparse
from contextlib import contextmanager
import ctypes
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HEALTH_URL = "http://127.0.0.1:9120/api/health"
STARTUP_TIMEOUT = 20.0
POLL_INTERVAL = 0.3


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


# Fixed loopback health checks must not use an environment proxy or follow a
# listener's redirect to a different application or remote host.
HEALTH_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _health_state() -> str:
    """An occupied/unrecognizable endpoint must never trigger a second core."""
    try:
        with HEALTH_OPENER.open(HEALTH_URL, timeout=3) as response:
            if response.geturl() != HEALTH_URL:
                return "occupied"
            payload = json.loads(response.read(65537))
            return "ready" if response.status == 200 and isinstance(payload, dict) and payload.get("service") == "atlas-core" else "occupied"
    except urllib.error.HTTPError:
        return "occupied"
    except urllib.error.URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            return "offline"
    except (OSError, ValueError):
        pass
    endpoint = urllib.parse.urlsplit(HEALTH_URL)
    try:
        with socket.create_connection((endpoint.hostname, endpoint.port), timeout=3):
            return "occupied"
    except ConnectionRefusedError:
        return "offline"
    except OSError:
        # An unresponsive listener may belong to another app. Fail conservatively.
        return "occupied"


def ready() -> bool:
    return _health_state() == "ready"


def spawn_hidden(executable, arguments, cwd, log=None):
    stream = open(log, "ab") if log else subprocess.DEVNULL
    try:
        return subprocess.Popen([str(executable), *map(str, arguments)], cwd=str(cwd),
                                stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                                close_fds=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    finally:
        if log:
            stream.close()


@contextmanager
def _launch_lock(logs: Path):
    # Both startup and manual launch share this short-lived interprocess lock.
    import msvcrt
    with (logs / "desktop-launcher.lock").open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + STARTUP_TIMEOUT + 5
        while True:
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Another Atlas launch is still starting; try opening Atlas again")
                time.sleep(POLL_INTERVAL)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def run(root: Path, show_window: bool = False, view: str | None = None) -> None:
    if view not in (None, "settings", "bots", "screen", "voice", "overview", "studio"):
        raise ValueError("Unsupported Atlas view")
    show_window = show_window or view is not None
    root = Path(root).resolve()
    if not root.is_dir():
        raise FileNotFoundError("The Atlas installation folder is missing")
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    logger = logging.Logger("atlas-launcher")
    handler = logging.FileHandler(logs / "desktop-launcher.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    try:
        native = root / "atlas-dashboard" / "app" / "Atlas Dashboard.exe"
        desktop_app_dir = root / "atlas-dashboard" / "desktop-app"
        electron_bin = desktop_app_dir / "node_modules" / "electron" / "dist" / "electron.exe"
        native_args_prefix: list[str] = []
        if not native.is_file() and electron_bin.is_file():
            native = electron_bin
            native_args_prefix = [str(desktop_app_dir)]
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if not pythonw.is_file():
            pythonw = Path(sys.executable)
        server = root / "atlas-core" / "server.py"
        bar = root / "app" / "bar" / "Atlas.exe"
        bridge = root / "integrations" / "coucou" / "coucou_bridge.py"
        def launch_bar():
            disabled = root / "app" / "bar" / "disabled.flag"
            if disabled.is_file() or not bar.is_file():
                return  # island bar in Atlas Dashboard is active instead
            if not bridge.is_file() or not pythonw.is_file():
                return
            spawn_hidden(pythonw, [bridge, "--root", root, "--launch", "--bar", bar], root)
        with _launch_lock(logs):
            health = _health_state()
            if health == "occupied":
                launch_bar()
                raise RuntimeError("The Atlas backend port is occupied by another service or is unresponsive; close the conflicting app and retry")
            if health != "ready":
                if not server.is_file() or not pythonw.is_file():
                    if pythonw.is_file():
                        launch_bar()
                    raise FileNotFoundError("Atlas runtime or windowless Python is missing; repair the Atlas installation")
                try:
                    spawn_hidden(pythonw, [server], server.parent, logs / "atlas-core-launch.log")
                except OSError:
                    launch_bar()
                    raise
                deadline = time.monotonic() + STARTUP_TIMEOUT
                while time.monotonic() < deadline:
                    if ready():
                        break
                    time.sleep(POLL_INTERVAL)
                else:
                    launch_bar()
                    raise RuntimeError("Atlas did not become ready before the startup timeout; see atlas-core-launch.log and try again")
            launch_bar()
            if show_window:
                if native.is_file():
                    # The native app owns window reuse/focus for a second invocation.
                    view_args = [f"--atlas-view={view}"] if view else []
                    spawn_hidden(native, [*native_args_prefix, *view_args], desktop_app_dir if native_args_prefix else native.parent)
                else:
                    import webbrowser
                    webbrowser.open("http://127.0.0.1:9120/" + (f"#{view}" if view else ""))
            elif (root / "app" / "bar" / "disabled.flag").is_file() and native.is_file():
                # Start hidden in System Tray + Top Island Bar mode on Windows login.
                spawn_hidden(native, [*native_args_prefix, "--atlas-hidden"], desktop_app_dir if native_args_prefix else native.parent)
        logger.info("Atlas ready; full_window=%s", show_window)
    except Exception:
        logger.exception("Atlas launch failed")
        raise
    finally:
        handler.close()
        logger.removeHandler(handler)


def show_error_dialog(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, "Atlas could not open", 0x10)


def startup_setting(root: Path, action: str) -> bool:
    """Settings uses the same backed-up shortcut transaction as installation."""
    sys.path.insert(0, str(root / 'app/startup-tools'))
    import install_engine
    from windows_links import WindowsLinks
    state=json.loads((root/'app/install-state.json').read_text(encoding='utf-8'))
    profile=Path(state['profile'])
    shell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    links=WindowsLinks(profile,shell,root)
    if action in ('enable','disable'):
        install_engine.configure_startup(root,profile,links,enabled=action=='enable')
    path=profile/'Atlas.lnk'
    if not path.exists():return False
    entry=links.read(path)
    args=f'"{root / "app/atlas_launcher.py"}" --root "{root}" --startup'
    return entry.get('target','').lower()==state['pythonw'].lower() and entry.get('arguments')==args


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--open", action="store_true")
    mode.add_argument("--startup", action="store_true")
    parser.add_argument("--view", choices=("settings", "bots", "screen", "voice", "overview", "studio"))
    parser.add_argument("--startup-setting", choices=("status","enable","disable"))
    arguments = parser.parse_args(argv)
    try:
        if arguments.startup_setting:
            print(json.dumps({'enabled':startup_setting(arguments.root.resolve(),arguments.startup_setting)}))
            return 0
        run(arguments.root, arguments.open, arguments.view)
        return 0
    except Exception as error:
        if arguments.startup_setting:
            logs=arguments.root/'logs'
            logs.mkdir(parents=True,exist_ok=True)
            with (logs/'desktop-launcher.log').open('a',encoding='utf-8') as stream:
                stream.write(f'Startup setting failed: {error}\n')
            if sys.stderr:
                print(f'Atlas startup setting failed: {error}',file=sys.stderr)
        if arguments.open or arguments.view:
            show_error_dialog(f"{error}\n\nTry opening Atlas again after repairing the problem.\nLaunch log: {arguments.root / 'logs' / 'desktop-launcher.log'}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
