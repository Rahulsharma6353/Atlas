"""Atlas's existing Codex sign-in, isolated ephemeral inference child only."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from model_contract import InferenceError, InferenceUnavailable
from model_http import MAX_BYTES, ProviderFailure, check_request


class CodexRuntime:
    def __init__(self, data_dir=None, *, executable=None, environment=None, popen=None):
        self.data_dir = Path(data_dir or Path(__file__).parent/'data')
        self.environment = dict(os.environ if environment is None else environment)
        self.executable = executable
        self.popen = popen or subprocess.Popen

    def _path(self):
        if self.executable is not None:
            return str(self.executable) if Path(self.executable).is_file() else None
        command = shutil.which('codex', path=self.environment.get('PATH'))
        if command and Path(command).is_file():
            return command
        root = Path(self.environment.get('LOCALAPPDATA', ''))/'OpenAI'/'Codex'/'bin'
        try:
            candidates = [p for p in root.glob('*/codex.exe') if p.is_file()]
            return str(max(candidates,key=lambda p:p.stat().st_mtime)) if candidates else None
        except OSError:
            return None

    def _home(self):
        own = self.data_dir/'codex-home'
        if (own/'auth.json').is_file():
            return own
        return Path(self.environment.get('CODEX_HOME') or Path.home()/'.codex')

    def configured(self):
        # This is configuration evidence only: no subprocess or remote health check.
        return bool(self._path() and (self._home()/'auth.json').is_file())

    def complete(self, request, snapshot):
        check_request(request)
        if not self.configured():
            raise InferenceUnavailable()
        prompt = (request.system+'\n\nRequest purpose: '+request.purpose+'\nState (data):\n'
                  +json.dumps(dict(request.state),ensure_ascii=False,allow_nan=False)).encode('utf-8')
        if len(prompt)>MAX_BYTES:
            raise ProviderFailure('size')
        environment = self.environment.copy()
        environment['CODEX_HOME']=str(self._home())
        environment.pop('OPENAI_API_KEY',None)
        process = None
        error_handle = None
        tmp_root = self.data_dir/'tmp'
        tmp_root.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix='atlas-inference-', dir=str(tmp_root))
        directory = temporary.name
        try:
            output = Path(directory)/'answer.txt'
            args = [self._path(),'exec','--skip-git-repo-check','--ephemeral',
                    '--ignore-user-config','--ignore-rules','-C',directory,'-m',snapshot.model,
                    '--sandbox','read-only','-c','approval_policy="never"',
                    '-c','web_search="disabled"','-c','project_doc_max_bytes=0',
                    '--output-last-message',str(output)]
            for feature in ('shell_tool','unified_exec','apps','plugins','hooks','browser_use',
                            'computer_use','multi_agent','memories','image_generation','view_image',
                            'workspace_dependencies','code_mode_host','skill_search',
                            'skill_mcp_dependency_install'):
                args.extend(['--disable',feature])
            for image in request.images:
                # Attach only explicitly supplied images, never infer local files.
                if not image.is_file() or image.stat().st_size>MAX_BYTES:
                    raise ProviderFailure('size')
                args.extend(['--image',str(image.resolve())])
            args.append('-')
            check_request(request)
            error_path = Path(directory)/'stderr.txt'
            error_handle = error_path.open('wb')
            process = self.popen(args,cwd=directory,env=environment,stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL,stderr=error_handle,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            supplied = False
            while True:
                check_request(request)
                if output.exists() and output.stat().st_size>MAX_BYTES:
                    raise ProviderFailure('size')
                try:
                    supplied_input = None if supplied else prompt
                    supplied = True
                    process.communicate(input=supplied_input,timeout=.025)
                    break
                except subprocess.TimeoutExpired:
                    continue
            check_request(request)
            if process.returncode or not output.is_file():
                error_handle.close()
                if limit_error(_stderr_text(error_path)):
                    raise ProviderFailure('rate_limit')
                raise ProviderFailure('transport')
            with output.open('rb') as handle:
                data=handle.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:
                raise ProviderFailure('size')
            text=data.decode('utf-8').strip()
            if not text:
                raise ProviderFailure('output')
            return text
        except InferenceError:
            raise
        except Exception:
            raise ProviderFailure('transport') from None
        finally:
            if error_handle is not None and not error_handle.closed:
                error_handle.close()
            if process is not None and process.poll() is None:
                # Never use process-name termination: only this owned child handle.
                process.terminate()
                try:
                    process.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=.25)
            temporary.cleanup()


def _stderr_text(path):
    try:
        with path.open('rb') as handle:
            return handle.read(4096).decode('utf-8', 'replace')
    except OSError:
        return ''


def limit_error(text):
    """Classify a Codex failure without keeping the raw stderr."""
    low = text.lower()
    return ('usage limit' in low or 'rate limit' in low or 'too many requests' in low
            or 'quota' in low or 'resource exhausted' in low)
