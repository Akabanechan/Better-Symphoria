"""Click-through digits and halo, independent of the background opacity."""
import ctypes as c
from ctypes import wintypes as w
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFilter, ImageChops, ImageFont
from azur_promilia_lumi import render_lumi, state_key


class Blend(c.Structure):
    _fields_=[('op',c.c_ubyte),('flags',c.c_ubyte),('alpha',c.c_ubyte),('format',c.c_ubyte)]


class BitmapHeader(c.Structure):
    _fields_=[('size',w.DWORD),('width',w.LONG),('height',w.LONG),('planes',w.WORD),
              ('bits',w.WORD),('compression',w.DWORD),('bytes',w.DWORD),
              ('xppm',w.LONG),('yppm',w.LONG),('used',w.DWORD),('important',w.DWORD)]


@lru_cache(maxsize=4)
def digit_font(size):
    for name in ('segoeuib.ttf','arialbd.ttf'):
        try:return ImageFont.truetype(name,size)
        except OSError:pass
    return ImageFont.load_default(size=size)


def layer_masks(width,height,box,scale,label,font_size,active,pad):
    # Use the same anti-aliased glyphs for the number and its outer glow.
    digits=Image.new('L',(width+2*pad,height+2*pad))
    font=digit_font(font_size)
    left,top,right,bottom=font.getbbox(label)
    glyph=Image.new('L',(right-left,bottom-top))
    ImageDraw.Draw(glyph).text((-left,-top),label,font=font,fill=255)
    # Center the ink itself, excluding unequal side bearings on digits like 1.
    glyph=glyph.crop(glyph.getbbox())
    digits.paste(glyph,(pad+round((box[0]-glyph.width)/2),pad+round((height-glyph.height)/2)))
    if not active:return digits,None
    mask=digits.copy()
    ImageDraw.Draw(mask).rounded_rectangle(tuple(v+pad for v in box),radius=6*scale,fill=255)
    wide=mask.filter(ImageFilter.GaussianBlur(8*scale)).point(lambda a:min(255,round(a*1.8)))
    near=mask.filter(ImageFilter.GaussianBlur(2.5*scale))
    alpha=ImageChops.add(wide,near)
    return digits,ImageChops.subtract(alpha,mask)


def layer_pixels(digits,halo,color,alpha):
    # Fade only the glow. The glyph itself stays fully legible at all times.
    number=Image.new('RGBA',digits.size,color)
    number.putalpha(digits)
    if halo is not None:
        light=Image.new('RGBA',digits.size,(45,255,173,0))
        light.putalpha(halo.point(lambda v:round(v*alpha/255)))
        number=Image.alpha_composite(light,number)
    return number.convert('RGBa').tobytes('raw','BGRa')


class GlowLayer:
    def __init__(self,owner):
        self.u=c.WinDLL('user32',use_last_error=True);self.g=c.WinDLL('gdi32',use_last_error=True)
        self.u.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,c.c_void_p]
        self.u.CreateWindowExW.restype=w.HWND
        self.u.GetDC.argtypes=[w.HWND];self.u.GetDC.restype=w.HDC
        self.u.ReleaseDC.argtypes=[w.HWND,w.HDC]
        self.u.ShowWindow.argtypes=[w.HWND,c.c_int]
        self.u.DestroyWindow.argtypes=[w.HWND]
        self.u.UpdateLayeredWindow.argtypes=[w.HWND,w.HDC,c.POINTER(w.POINT),c.POINTER(w.SIZE),w.HDC,c.POINTER(w.POINT),w.DWORD,c.POINTER(Blend),w.DWORD]
        self.g.CreateCompatibleDC.argtypes=[w.HDC];self.g.CreateCompatibleDC.restype=w.HDC
        self.g.CreateDIBSection.argtypes=[w.HDC,c.POINTER(BitmapHeader),w.UINT,c.POINTER(c.c_void_p),w.HANDLE,w.DWORD]
        self.g.CreateDIBSection.restype=w.HBITMAP
        self.g.SelectObject.argtypes=[w.HDC,w.HANDLE];self.g.SelectObject.restype=w.HANDLE
        self.g.DeleteObject.argtypes=[w.HANDLE];self.g.DeleteDC.argtypes=[w.HDC]
        self.hwnd=self.u.CreateWindowExW(0x80000|0x20|0x80|0x08000000,'STATIC','Azur Promilia Overlay Halo',0x80000000,0,0,1,1,owner,None,None,None)
        if not self.hwnd:raise c.WinError(c.get_last_error())
        self.key=None;self.shape=None;self.paint=None;self.visible=False

    def hide(self):
        if self.visible:self.u.ShowWindow(self.hwnd,0);self.visible=False;self.key=None

    def show(self,x,y,width,height,box,scale,strength,label,color,font_size):
        pad=round(24*scale)
        shape=(width,height,tuple(box),scale,label,font_size,strength>0)
        if self.shape!=shape:
            self.masks=layer_masks(*shape,pad)
            self.shape=shape
        alpha=round(max(0,min(1,strength))*255)
        paint=(shape,color,alpha)
        if self.paint!=paint:
            self.pixels=layer_pixels(*self.masks,color,alpha)
            self.paint=paint
        self._present(x-pad,y-pad,width+2*pad,height+2*pad,paint)

    def show_lumi(self,x,y,width,height,number_size,state,previous,index):
        # Keep time and animation running. Only reuse pixels, never window position.
        paint=('lumi',width,height,number_size,state_key(width,state),state_key(width,previous),index)
        if self.paint!=paint:
            surface,self.top=render_lumi(width,height,number_size,state,previous,index)
            self.pixels=surface.convert('RGBa').tobytes('raw','BGRa')
            self.paint=paint
        self._present(x,y-self.top,width,height+self.top,paint)

    def _present(self,x,y,width,height,paint):
        key=(x,y,paint)
        if self.key==key:return
        screen=self.u.GetDC(None);dc=self.g.CreateCompatibleDC(screen)
        bits=c.c_void_p();header=BitmapHeader(c.sizeof(BitmapHeader),width,-height,1,32,0,0,0,0,0,0)
        bitmap=self.g.CreateDIBSection(screen,c.byref(header),0,c.byref(bits),None,0)
        if not bitmap:
            self.g.DeleteDC(dc);self.u.ReleaseDC(None,screen)
            raise c.WinError(c.get_last_error())
        old=self.g.SelectObject(dc,bitmap)
        try:
            c.memmove(bits,self.pixels,len(self.pixels))
            if not self.u.UpdateLayeredWindow(self.hwnd,screen,c.byref(w.POINT(x,y)),c.byref(w.SIZE(width,height)),dc,c.byref(w.POINT(0,0)),0,c.byref(Blend(0,0,255,1)),2):
                raise c.WinError(c.get_last_error())
            self.u.ShowWindow(self.hwnd,4);self.visible=True;self.key=key
        finally:
            self.g.SelectObject(dc,old);self.g.DeleteObject(bitmap);self.g.DeleteDC(dc);self.u.ReleaseDC(None,screen)

    def close(self):
        if self.hwnd:self.u.DestroyWindow(self.hwnd);self.hwnd=None
