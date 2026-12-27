"""HWND-based WGC capture; keep only fresh native-resolution buff ROIs."""
import ctypes
from ctypes import wintypes
import threading
import time
import cv2


def crop_client(frame, client, bounds):
    """Resolve physical-pixel capture origin, rejecting resize/race mismatches."""
    x,y,w,h=client
    fh,fw=frame.shape[:2]
    for left,top,right,bottom in bounds:
        if (right-left,bottom-top)!=(fw,fh):continue
        dx,dy=x-left,y-top
        if 0<=dx and 0<=dy and dx+w<=fw and dy+h<=fh:
            return frame[dy:dy+h,dx:dx+w]
    if (fw,fh)==(w,h):return frame
    raise ValueError('窗口尺寸正在变化，等待匹配的 WGC 帧')


class WgcCapture:
    def __init__(self,hwnd):
        from windows_capture import WindowsCapture
        self.hwnd=hwnd;self.lock=threading.Lock();self.latest=None
        self.error=None;self.closed=False;self.last_time=0
        self.minimum_interval=.12
        self.user=ctypes.WinDLL('user32',use_last_error=True)
        self.dwm=ctypes.WinDLL('dwmapi')
        self.user.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        self.user.ClientToScreen.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.POINT)]
        self.user.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        self.user.IsIconic.argtypes=[wintypes.HWND]
        self.dwm.DwmGetWindowAttribute.argtypes=[wintypes.HWND,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD]
        self.capture=WindowsCapture(window_hwnd=hwnd,cursor_capture=False)
        self.capture.frame_handler=self._frame
        self.capture.closed_handler=self._closed
        self.control=self.capture.start_free_threaded()

    def _geometry(self):
        r=wintypes.RECT();p=wintypes.POINT();wr=wintypes.RECT();dr=wintypes.RECT()
        if not self.user.GetClientRect(self.hwnd,ctypes.byref(r)) or not self.user.ClientToScreen(self.hwnd,ctypes.byref(p)):
            raise RuntimeError('无法读取窗口客户区')
        bounds=[]
        if self.dwm.DwmGetWindowAttribute(self.hwnd,9,ctypes.byref(dr),ctypes.sizeof(dr))==0:
            bounds.append((dr.left,dr.top,dr.right,dr.bottom))
        if self.user.GetWindowRect(self.hwnd,ctypes.byref(wr)):
            bounds.append((wr.left,wr.top,wr.right,wr.bottom))
        return (p.x,p.y,r.right,r.bottom),bounds

    def _frame(self,frame,control):
        if self.closed:control.stop();return
        now=time.monotonic()
        if now-self.last_time<self.minimum_interval or self.user.IsIconic(self.hwnd):return
        self.last_time=now
        try:
            client,bounds=self._geometry()
            image=crop_client(frame.frame_buffer,client,bounds)
            h,w=image.shape[:2]
            if w<600 or h<400:raise ValueError('游戏窗口客户区过小')
            scale=h/1200
            # WGC owns the padded BGRA buffer until this callback returns.
            # Convert only the buff strip into an independent packed BGR array.
            strip=image[round(h-100*scale):round(h-15*scale),
                        max(0,round(w/2-240*scale)):round(w/2+260*scale)]
            roi=cv2.cvtColor(strip,cv2.COLOR_BGRA2BGR)
            with self.lock:
                if self.closed:return
                self.latest=(roi,(w,h),now);self.error=None
        except Exception as exc:
            with self.lock:self.error=str(exc);self.latest=None

    def _closed(self):
        with self.lock:self.closed=True;self.latest=None

    def set_fast(self,enabled):
        # Only ROI preparation is accelerated; retain just the latest frame.
        self.minimum_interval=.04 if enabled else .12

    def take(self):
        """Consume each capture at most once, even if the pixels never change."""
        with self.lock:
            if self.closed:raise RuntimeError('WGC 捕获会话已关闭，请重新开始识别')
            if self.error:raise RuntimeError(self.error)
            if self.latest is not None:
                roi,size,received=self.latest
                self.latest=None
                if time.monotonic()-received<1:return roi,size
        if self.control.is_finished():
            self.control.wait() # Surface any native capture failure.
            raise RuntimeError('WGC 捕获已停止，请重新开始识别')
        return None

    def close(self):
        with self.lock:self.closed=True;self.latest=None
        # Joining native capture must not hold the lock needed by its callbacks.
        try:self.control.stop()
        finally:
            self.capture.frame_handler=None
            self.capture.closed_handler=None
