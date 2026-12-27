"""Local audio import and non-blocking Windows MCI playback."""
import ctypes
import hashlib
from pathlib import Path
import queue
import threading
import uuid


def import_audio(source, folder):
    source, folder = Path(source), Path(folder)
    if source.suffix.lower() not in ('.mp3', '.wav'):
        raise ValueError('请选择 MP3 或 WAV 音频')
    data = source.read_bytes()
    if not data:
        raise ValueError('音频文件为空')
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / (source.stem + '-' + hashlib.sha256(data).hexdigest()[:12] + source.suffix.lower())
    if not destination.exists():
        destination.write_bytes(data)
    return destination


class MciPlayer:
    def __init__(self):
        self.dll = ctypes.WinDLL('winmm')
        self.dll.mciSendStringW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        self.dll.mciSendStringW.restype = ctypes.c_uint
        self.dll.mciGetErrorStringW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
        self.alias = 'azurpromilia' + uuid.uuid4().hex
        self.path = None

    def command(self, text):
        result = ctypes.create_unicode_buffer(512)
        error = self.dll.mciSendStringW(text, result, len(result), None)
        if error:
            self.dll.mciGetErrorStringW(error, result, len(result))
            raise RuntimeError(result.value or f'音频错误 {error}')
        return result.value

    def load(self, path):
        path = str(Path(path).resolve())
        if path == self.path:
            return
        self.close()
        if not Path(path).is_file():
            raise FileNotFoundError('音频文件不存在，请重新选择')
        self.command(f'open "{path}" type mpegvideo alias {self.alias}')
        self.path = path

    def volume(self, value):
        if self.path:
            self.command(f'setaudio {self.alias} volume to {round(max(0, min(1, value))*1000)}')

    def play(self):
        self.command(f'play {self.alias} from 0')

    def stop(self):
        if self.path:
            self.command(f'stop {self.alias}')

    def close(self):
        if self.path:
            self.command(f'close {self.alias}')
            self.path = None


class AudioAlert:
    """All decoder calls run on one worker, never the capture/Tk thread."""
    def __init__(self, factory=MciPlayer):
        self.commands = queue.Queue()
        self.events = queue.Queue()
        self.closed = False
        self.thread = threading.Thread(target=self._run, args=(factory,), daemon=True)
        self.thread.start()

    def configure(self, path, volume, enabled):
        if not self.closed:
            self.commands.put(('configure', (path, volume, enabled)))

    def play(self, preview=False):
        if not self.closed:
            self.commands.put(('play', preview))

    def stop(self):
        if not self.closed:
            self.commands.put(('stop', None))

    def close(self):
        if not self.closed:
            self.closed = True
            self.commands.put(('close', None))
            self.thread.join(timeout=2)

    def _run(self, factory):
        player = None
        enabled = False
        ready = False
        while True:
            command, args = self.commands.get()
            try:
                if command == 'close':
                    if player: player.close()
                    return
                if player is None: player = factory()
                if command == 'configure':
                    path, volume, enabled = args
                    ready = False
                    if not enabled: player.stop()
                    player.load(path)
                    player.volume(volume)
                    ready = True
                    self.events.put('音频已就绪')
                elif command == 'play' and ready and (enabled or args):
                    player.play()
                    self.events.put('正在试听' if args else '已播放风息提示音')
                elif command == 'stop':
                    player.stop()
            except Exception as exc:
                self.events.put('音频不可用：' + str(exc))
            finally:
                self.commands.task_done()

    def messages(self):
        while True:
            try: yield self.events.get_nowait()
            except queue.Empty: return
