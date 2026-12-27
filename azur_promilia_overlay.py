"""Windows Graphics Capture and a local floating status panel."""
import sys, json, time, ctypes
from ctypes import wintypes
from pathlib import Path
# Mutable data travels with the executable, outside the frozen runtime.
ROOT=Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent
sys.dont_write_bytecode=True
from azur_promilia_recognizer import Recognizer, Reading
from azur_promilia_buff_tracker import BuffTracker
from azur_promilia_audio_alert import AudioAlert, import_audio
from azur_promilia_window_position import visible_position
from azur_promilia_wgc_capture import WgcCapture
from azur_promilia_glow_layer import GlowLayer
from azur_promilia_lumi import prepare_lumi
from azur_promilia_overlay_bar import PhaseBar, TRANSPARENT, rounded_points
from azur_promilia_version import APP_TITLE, RELEASE_NAME, VERSION
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

user32=ctypes.WinDLL('user32',use_last_error=True)
kernel32=ctypes.WinDLL('kernel32',use_last_error=True)
kernel32.CreateEventW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.BOOL,wintypes.LPCWSTR]
kernel32.CreateEventW.restype=wintypes.HANDLE
kernel32.SetEvent.argtypes=[wintypes.HANDLE]
kernel32.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
kernel32.WaitForSingleObject.restype=wintypes.DWORD
kernel32.CloseHandle.argtypes=[wintypes.HANDLE]
user32.GetParent.argtypes=[wintypes.HWND]
user32.GetParent.restype=wintypes.HWND
user32.IsWindow.argtypes=[wintypes.HWND]
user32.IsIconic.argtypes=[wintypes.HWND]
user32.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
user32.GetWindowTextLengthW.argtypes=[wintypes.HWND]
user32.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
user32.IsWindowVisible.argtypes=[wintypes.HWND]
get_style=user32.GetWindowLongPtrW
get_style.argtypes=[wintypes.HWND,ctypes.c_int]
get_style.restype=ctypes.c_ssize_t
set_style=user32.SetWindowLongPtrW
set_style.argtypes=[wintypes.HWND,ctypes.c_int,ctypes.c_ssize_t]
set_style.restype=ctypes.c_ssize_t
try: user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except (AttributeError,OSError): user32.SetProcessDPIAware()

def monitor_work_areas():
    class MonitorInfo(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('monitor',wintypes.RECT),
                  ('work',wintypes.RECT),('flags',wintypes.DWORD)]
    areas=[]
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HANDLE,wintypes.HDC,
                                   ctypes.POINTER(wintypes.RECT),wintypes.LPARAM)
    user32.GetMonitorInfoW.argtypes=[wintypes.HANDLE,ctypes.POINTER(MonitorInfo)]
    @callback_type
    def callback(handle,dc,rect,data):
        info=MonitorInfo();info.size=ctypes.sizeof(info)
        if user32.GetMonitorInfoW(handle,ctypes.byref(info)):
            r=info.work;areas.append((r.left,r.top,r.right,r.bottom))
        return True
    user32.EnumDisplayMonitors(None,None,callback,0)
    return areas

def windows():
    result=[]
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    @callback_type
    def callback(hwnd,_):
        if user32.IsWindowVisible(hwnd):
            length=user32.GetWindowTextLengthW(hwnd)
            if length:
                text=ctypes.create_unicode_buffer(length+1)
                user32.GetWindowTextW(hwnd,text,length+1)
                rect=wintypes.RECT()
                if user32.GetClientRect(hwnd,ctypes.byref(rect)) and rect.right>=600 and rect.bottom>=400:
                    result.append((hwnd,text.value))
        return True
    user32.EnumWindows(callback,0)
    return result

class App:
    def __init__(self,root,show_event=None):
        self.show_event=show_event
        self.root=root; self.reader=Recognizer(); self.hwnd=None
        self.wgc=None
        self.running=False
        self.stable=BuffTracker()
        self.display_reading=Reading()
        self.hint=tk.StringVar(value='')
        self.drag=None; self.frame_time=0
        self.config={"x":60,"y":180,"background_opacity":.65,
                     "overlay_scale":1.0,"number_size":18,"overlay_locked":False,"overlay_visible":True,
                     "lumi":True,"lumi_opacity":0.,
                     "audio_path":"audio/FFXIV_Limit_Break_Charged.mp3","audio_volume":.6,"audio_enabled":True}
        self.config_path=ROOT/'azur_promilia_settings.json'
        if self.config_path.exists():
            try: self.config.update(json.loads(self.config_path.read_text(encoding='utf-8')))
            except (ValueError,OSError): pass
        self.config.pop("ui_scale",None)
        self.locked=bool(self.config["overlay_locked"])
        self.hidden=not bool(self.config["overlay_visible"])
        self.audio=AudioAlert()
        root.title(APP_TITLE); root.geometry('540x640+500+120')
        if getattr(sys,'frozen',False):
            root.iconbitmap(default=str(Path(__file__).with_name(RELEASE_NAME+'.ico')))
        ttk.Style(root).configure('TButton',padding=(7,5))
        button_gap=8
        root.protocol('WM_DELETE_WINDOW',self.close)
        panel=ttk.Frame(root,padding=18); panel.pack(fill='both',expand=True)
        row=ttk.Frame(panel);row.pack(fill='x',pady=(0,14))
        ttk.Label(row,text='西芙莉雅状态监测',font=('Microsoft YaHei UI',14,'bold')).pack(side='left')
        ttk.Label(row,text=f'v{VERSION}').pack(side='right')
        row=ttk.Frame(panel); row.pack(fill='x')
        row.columnconfigure(0,weight=1)
        self.choice=ttk.Combobox(row,state='readonly',width=1)
        self.choice.grid(row=0,column=0,sticky='ew',ipady=3)
        self.refresh_button=ttk.Button(row,text='刷新窗口',width=8,command=self.refresh)
        self.refresh_button.grid(row=0,column=1,padx=(10,0),sticky='ns')
        row=ttk.Frame(panel); row.pack(fill='x',pady=14)
        actions=[]
        for column,(label,command) in enumerate([
                ('开始实时识别',self.start_live),('停止',self.stop),
                ('重置悬浮窗位置',self.reset_position)]):
            row.columnconfigure(2*column,weight=1,uniform='actions')
            if column:row.columnconfigure(2*column-1,minsize=button_gap)
            button=ttk.Button(row,text=label,command=command,width=0)
            button.grid(row=0,column=2*column,sticky='ew')
            actions.append(button)
        row=ttk.Frame(panel);row.pack(fill='x')
        row.columnconfigure(0,weight=1,uniform='overlay_controls')
        row.columnconfigure(1,weight=1,uniform='overlay_controls')
        row.columnconfigure(2,weight=1,uniform='overlay_controls')
        self.lock_enabled=tk.BooleanVar(value=self.locked)
        self.overlay_visible=tk.BooleanVar(value=not self.hidden)
        self.lock_check=ttk.Checkbutton(row,text='锁定悬浮窗',variable=self.lock_enabled,command=self.apply_lock)
        self.lock_check.grid(row=0,column=0,sticky='w',padx=(0,8))
        self.visibility_check=ttk.Checkbutton(row,text='显示悬浮窗',variable=self.overlay_visible,command=self.apply_visibility)
        self.visibility_check.grid(row=0,column=1,sticky='w')
        self.lumi=tk.BooleanVar(value=self.config['lumi'])
        # Keep the saved "lumi" flag compatible with earlier releases.
        self.skin_check=ttk.Checkbutton(row,text='量谱简洁显示',variable=self.lumi,
                                        onvalue=0,offvalue=1,command=self.change_skin)
        self.skin_check.grid(row=0,column=2,sticky='w')
        row=ttk.Frame(panel);row.pack(fill='x',pady=(12,0))
        row.columnconfigure(1,weight=1)
        ttk.Label(row,text='背景不透明度',width=14).grid(row=0,column=0,sticky='w')
        self.opacity=tk.DoubleVar(value=max(0,min(1,float(self.config[self.opacity_key()]))))
        self.opacity_text=tk.StringVar(value=f'{round(self.opacity.get()*100)}%')
        opacity_slider=ttk.Scale(row,from_=0,to=1,variable=self.opacity,command=self.change_opacity,length=140)
        opacity_slider.grid(row=0,column=1,sticky='ew',padx=12)
        opacity_slider.bind('<ButtonRelease-1>',lambda e:self.save())
        opacity_slider.bind('<KeyRelease>',lambda e:self.save())
        ttk.Label(row,textvariable=self.opacity_text,width=6,anchor='e').grid(row=0,column=2,sticky='e')
        self.overlay_scale=tk.DoubleVar(value=max(.5,min(2.5,float(self.config['overlay_scale']))))
        self.number_size=tk.DoubleVar(value=max(10,min(40,float(self.config['number_size']))))
        self.overlay_scale_text=tk.StringVar()
        self.number_size_text=tk.StringVar()
        for label,variable,low,high,textvar in [
            ('悬浮窗整体缩放',self.overlay_scale,.5,2.5,self.overlay_scale_text),
            ('数字字号（基准）',self.number_size,10,40,self.number_size_text)]:
            row=ttk.Frame(panel);row.pack(fill='x',pady=(10,0))
            row.columnconfigure(1,weight=1)
            ttk.Label(row,text=label,width=14).grid(row=0,column=0,sticky='w')
            slider=ttk.Scale(row,from_=low,to=high,variable=variable,command=self.change_size,length=140)
            slider.grid(row=0,column=1,sticky='ew',padx=12)
            slider.bind('<ButtonRelease-1>',lambda e:self.save())
            slider.bind('<KeyRelease>',lambda e:self.save())
            ttk.Label(row,textvariable=textvar,width=6,anchor='e').grid(row=0,column=2,sticky='e')
        audio_box=ttk.LabelFrame(panel,text='风语转为风息时的提示音',padding=10)
        audio_box.pack(fill='x',pady=(14,0))
        self.audio_enabled=tk.BooleanVar(value=self.config['audio_enabled'])
        self.audio_volume=tk.DoubleVar(value=max(0,min(1,float(self.config['audio_volume']))))
        self.audio_volume_text=tk.StringVar(value=f'{round(self.audio_volume.get()*100)}%')
        self.audio_name=tk.StringVar(value=Path(self.config['audio_path']).name)
        self.audio_status=tk.StringVar(value='正在准备音频…')
        audio_actions=ttk.Frame(audio_box);audio_actions.pack(fill='x')
        audio_actions.columnconfigure(0,weight=1)
        audio_actions.columnconfigure(2,minsize=button_gap)
        ttk.Checkbutton(audio_actions,text='启用提示音',variable=self.audio_enabled,command=self.change_audio_enabled).grid(row=0,column=0,sticky='w',padx=(0,button_gap))
        # Match the upper buttons despite the audio group's extra border and padding.
        for column,(label,command) in enumerate([('选择音频…',self.select_audio),('试听',lambda:self.audio.play(preview=True))],1):
            slot=2*column-1
            ttk.Button(audio_actions,text=label,command=command,width=0).grid(row=0,column=slot,sticky='ew')
            actions[column].bind('<Configure>',lambda event,c=slot:audio_actions.columnconfigure(c,minsize=event.width))
        ttk.Label(audio_box,textvariable=self.audio_name,wraplength=460).pack(anchor='w',pady=(6,0))
        row=ttk.Frame(audio_box);row.pack(fill='x',pady=(6,0))
        row.columnconfigure(1,weight=1)
        ttk.Label(row,text='音量',width=12).grid(row=0,column=0,sticky='w')
        volume_slider=ttk.Scale(row,from_=0,to=1,variable=self.audio_volume,command=self.change_audio_volume,length=140)
        volume_slider.grid(row=0,column=1,sticky='ew',padx=12)
        volume_slider.bind('<ButtonRelease-1>',lambda e:self.save())
        volume_slider.bind('<KeyRelease>',lambda e:self.save())
        ttk.Label(row,textvariable=self.audio_volume_text,width=6,anchor='e').grid(row=0,column=2,sticky='e')
        ttk.Label(audio_box,textvariable=self.audio_status,wraplength=460).pack(anchor='w',pady=(8,0))
        self.configure_audio()
        self.status=tk.StringVar(value='尚未开始')
        ttk.Label(panel,textvariable=self.status,wraplength=490).pack(anchor='w',pady=(14,0))
        ttk.Label(panel,textvariable=self.hint,wraplength=490).pack(anchor='w',pady=8)
        root.update_idletasks()
        # Tk requested sizes include actual system fonts and display scaling.
        min_width=max(540,panel.winfo_reqwidth())
        min_height=max(640,panel.winfo_reqheight())
        root.minsize(min_width,min_height)
        root.geometry(f'{min_width}x{min_height}+500+120')
        # Separate layered surfaces allow background alpha without fading the content.
        self.background=tk.Toplevel(root);self.background.withdraw();self.background.overrideredirect(True)
        self.background.configure(bg=TRANSPARENT)
        self.background.attributes('-topmost',True)
        self.background.attributes('-transparentcolor',TRANSPARENT)
        self.background.attributes('-alpha',self.opacity.get())
        self.background.geometry(f"360x56+{self.config['x']}+{self.config['y']}")
        self.back_canvas=tk.Canvas(self.background,width=360,height=56,bg=TRANSPARENT,highlightthickness=0,borderwidth=0,cursor='fleur')
        self.back_canvas.pack()
        self.back_plate=self.back_canvas.create_polygon(rounded_points(1,1,359,55,10),smooth=True,splinesteps=20,fill='#101a29',outline='#28364a')
        self.overlay=tk.Toplevel(root);self.overlay.withdraw(); self.overlay.overrideredirect(True)
        self.overlay.configure(bg=TRANSPARENT); self.overlay.attributes('-topmost',True)
        self.overlay.attributes('-transparentcolor',TRANSPARENT)
        self.overlay.attributes('-alpha',1.0)
        self.overlay.geometry(f"360x56+{self.config['x']}+{self.config['y']}")
        self.bar=PhaseBar(self.overlay);self.bar.pack()
        self.glow=None;self.glow_owner=None
        self.restore_task=None
        self.bar.effect_callback=self.update_glow
        self.bar.lumi_callback=self.update_lumi
        self.change_size()
        self.overlay.bind('<Configure>',self.sync_background)
        for window in [self.background,self.overlay,self.bar]:
            window.bind('<Map>',self.queue_overlay_restore)
        for widget in [self.overlay,self.bar,self.background,self.back_canvas]:
            widget.bind('<ButtonPress-1>',self.begin_drag)
            widget.bind('<B1-Motion>',self.move)
            widget.bind('<ButtonRelease-1>',lambda e:self.save())
        self.root.after_idle(self.restore_overlay_state)
        self.root.after(250,self.ensure_overlay_visible)
        self.root.after(350,self.warm_hud)
        self.refresh(); self.root.after(100,self.tick)

    def warm_hud(self):
        if self.lumi.get() and not self.hidden:
            prepare_lumi(self.bar.width,self.bar.height)

    def restore_overlay_state(self):
        if not self.hidden:
            self.restore_overlay(self.config['x'],self.config['y'])

    def queue_overlay_restore(self,event=None):
        if event is not None and event.widget not in (self.background,self.overlay,self.bar):return
        if self.hidden:return
        if self.restore_task is None:
            self.restore_task=self.root.after_idle(self.finish_overlay_restore)

    def finish_overlay_restore(self):
        self.restore_task=None
        if self.hidden or not self.overlay.winfo_ismapped() or not self.background.winfo_ismapped():return
        foreground=user32.GetParent(self.overlay.winfo_id()) or self.overlay.winfo_id()
        background=user32.GetParent(self.background.winfo_id()) or self.background.winfo_id()
        # Native ownership keeps the foreground above its plate without Tk's
        # transient remapping (which destroys/recreates the foreground wrapper).
        set_style(foreground,-8,background)
        self.background.attributes('-topmost',True)
        self.overlay.attributes('-topmost',True)
        self.overlay.lift()
        self.apply_lock(save=False)
        if self.glow_owner!=foreground or self.glow is None or not user32.IsWindow(self.glow.hwnd):
            if self.glow:self.glow.close()
            self.glow=GlowLayer(foreground);self.glow_owner=foreground
        self.bar.paint_key=None
        self.bar.render(time.monotonic())

    def update_glow(self,label,color,strength):
        if self.glow is None:return
        if self.hidden or not self.overlay.winfo_viewable():
            self.glow.hide();return
        self.glow.show(self.overlay.winfo_x(),self.overlay.winfo_y(),self.bar.width,self.bar.height,
                       (self.bar.track_left,self.bar.track_top,self.bar.track_right,self.bar.track_bottom),
                       self.bar.visual_scale,strength,label,color,self.bar.number_pixels)

    def update_lumi(self,state,previous,index):
        if self.glow is None:return
        if self.hidden or not self.overlay.winfo_viewable():
            self.glow.hide();return
        self.glow.show_lumi(self.overlay.winfo_x(),self.overlay.winfo_y(),self.bar.width,self.bar.height,
                            self.bar.number_size,state,previous,index)

    def restore_overlay(self,x,y):
        if self.hidden:return
        x,y=visible_position(x,y,self.bar.width,self.bar.height,monitor_work_areas())
        geometry=f'{self.bar.width}x{self.bar.height}+{x}+{y}'
        self.background.geometry(geometry);self.overlay.geometry(geometry)
        self.background.deiconify();self.overlay.deiconify()
        self.queue_overlay_restore()

    def ensure_overlay_visible(self):
        if not self.hidden:
            if self.overlay.winfo_ismapped():
                x,y=self.overlay.winfo_x(),self.overlay.winfo_y()
            else:
                x,y=self.config['x'],self.config['y']
            self.restore_overlay(x,y)

    def sync_background(self,event=None):
        if event is not None and event.widget!=self.overlay:return
        geometry=f'{self.bar.width}x{self.bar.height}+{self.overlay.winfo_x()}+{self.overlay.winfo_y()}'
        if self.background.winfo_geometry()!=geometry:
            self.background.geometry(geometry)
            self.queue_overlay_restore()

    def configure_audio(self):
        self.audio.configure(ROOT/self.config['audio_path'],self.audio_volume.get(),self.audio_enabled.get())

    def change_audio_enabled(self):
        self.configure_audio();self.save()

    def change_audio_volume(self,value):
        self.audio_volume_text.set(f'{round(float(value)*100)}%')
        self.configure_audio()

    def select_audio(self):
        path=filedialog.askopenfilename(title='选择风息提示音（自动复制到 audio 文件夹）',
                                       filetypes=[('音频','*.mp3 *.wav')])
        if not path:return
        try:
            imported=import_audio(path,ROOT/'audio')
        except (OSError,ValueError) as exc:
            return messagebox.showerror('无法导入音频',str(exc))
        self.config['audio_path']=imported.relative_to(ROOT).as_posix()
        self.audio_name.set(imported.name)
        self.audio_status.set('正在准备音频…')
        self.configure_audio();self.save()

    def change_size(self,value=None):
        scale=round(self.overlay_scale.get(),2)
        number_size=round(self.number_size.get())
        self.overlay_scale_text.set(f'{round(scale*100)}%')
        self.number_size_text.set(f'{number_size} pt')
        self.config.update(overlay_scale=scale,number_size=number_size)
        if not hasattr(self,'bar'):return
        width,height=self.bar.apply_layout(scale,number_size,self.lumi.get())
        self.back_canvas.configure(width=width,height=height)
        self.back_canvas.coords(self.back_plate,*rounded_points(1,1,width-1,height-1,10*scale))
        # A size-only geometry change keeps the user's current screen position.
        self.overlay.geometry(f'{width}x{height}')
        self.background.geometry(f'{width}x{height}')
        self.queue_overlay_restore()

    def opacity_key(self):
        return 'lumi_opacity' if self.lumi.get() else 'background_opacity'

    def change_skin(self):
        self.config['lumi']=self.lumi.get()
        self.opacity.set(self.config[self.opacity_key()])
        self.change_opacity(self.opacity.get())
        self.change_size()
        self.root.after_idle(self.warm_hud)
        self.root.after_idle(self.save)

    def apply_opacity(self):
        # Give an unlocked, fully transparent HUD a draggable surface.
        floor=.055 if self.lumi.get() and not self.locked else 0
        self.background.attributes('-alpha',max(floor,self.opacity.get()))

    def change_opacity(self,value):
        opacity=max(0,min(1,float(value)))
        self.opacity_text.set(f'{round(opacity*100)}%')
        self.config[self.opacity_key()]=opacity
        if hasattr(self,'background'):self.apply_opacity()

    def refresh(self):
        panel=user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        self.available=[(hwnd,title) for hwnd,title in windows() if hwnd!=panel]
        self.choice['values']=[title for hwnd,title in self.available]
        if self.available:
            index=next((i for i,(_,title) in enumerate(self.available)
                        if '蓝色星原' in title or 'azurpromilia' in ''.join(title.casefold().split())),0)
            self.choice.current(index)

    def begin_drag(self,event):
        if not self.locked: self.drag=(event.x_root-self.overlay.winfo_x(),event.y_root-self.overlay.winfo_y())

    def move(self,event):
        if not self.locked and self.drag:
            x,y=event.x_root-self.drag[0],event.y_root-self.drag[1]
            self.overlay.geometry(f'+{max(0,x)}+{max(0,y)}')

    def save(self):
        if self.overlay.winfo_ismapped():
            self.config.update(x=self.overlay.winfo_x(),y=self.overlay.winfo_y())
        self.config[self.opacity_key()]=self.opacity.get()
        self.config.update(overlay_locked=self.locked,overlay_visible=not self.hidden,lumi=self.lumi.get(),
                           overlay_scale=round(self.overlay_scale.get(),2),
                           number_size=round(self.number_size.get()),audio_volume=self.audio_volume.get(),
                           audio_enabled=self.audio_enabled.get())
        self.config_path.write_text(json.dumps(self.config,indent=2),encoding='utf-8')

    def reset_position(self):
        self.hidden=False;self.restore_overlay(60,180)
        self.sync_overlay_checks()
        self.root.after_idle(self.save)

    def sync_overlay_checks(self):
        self.lock_enabled.set(self.locked)
        self.overlay_visible.set(not self.hidden)

    def apply_lock(self,save=True):
        self.locked=self.lock_enabled.get()
        self.apply_opacity()
        for window in [self.background,self.overlay]:
            hwnd=user32.GetParent(window.winfo_id()) or window.winfo_id()
            style=get_style(hwnd,-20)
            set_style(hwnd,-20,(style | 0x80000 | 0x20 | 0x8000000) if self.locked else (style & ~0x20 & ~0x8000000))
        self.bar.set_locked(self.locked)
        self.back_canvas.configure(cursor='arrow' if self.locked else 'fleur')
        if save:
            self.hint.set('悬浮窗已锁定，鼠标穿透' if self.locked else '悬浮窗已解锁，可拖动')
            self.save()

    def stop(self):
        self.audio.stop()
        if self.wgc is not None:
            capture,self.wgc=self.wgc,None
            try:capture.close()
            except Exception as exc:self.status.set('WGC 关闭提示：'+str(exc))
        self.reader.reset()
        self.stable=BuffTracker()
        self.running=False; self.hwnd=None
        self.display_reading=Reading();self.draw_reading()
        self.hint.set('已停止'); self.status.set('已停止读取。')

    def start_live(self):
        index=self.choice.current()
        if index<0: return messagebox.showinfo('选择窗口','请先选择游戏窗口。')
        hwnd,title=self.available[index]
        if not user32.IsWindow(hwnd): self.refresh(); return
        self.stop()
        try:self.wgc=WgcCapture(hwnd)
        except Exception as exc:
            self.status.set('WGC 启动失败：'+str(exc));return
        self.hwnd=hwnd; self.running=True
        self.ensure_overlay_visible()
        self.draw_reading()
        self.status.set('WGC 已选择：'+title+'。后台可识别。')

    def present(self,reading,observing=True):
        reading=self.stable.update(reading,time.monotonic(),observing=observing)
        if self.stable.converted:self.audio.play()
        if self.wgc:self.wgc.set_fast(self.fast_confirmation())
        self.display_reading=reading
        self.draw_reading()
        if self.stable.converted:self.bar.flash()
        if self.hint.get()!=self.stable.note:self.hint.set(self.stable.note)

    def fast_confirmation(self):
        return self.stable.stacks is not None or self.stable.pending==('breath',)

    def draw_reading(self):
        reading=self.display_reading
        number=reading.stacks if reading.state=='stack' else reading.seconds
        self.bar.set_state(self.running,reading.state,number,self.stable.deadline,self.stable.paused_remaining)

    def tick(self):
        if self.show_event and kernel32.WaitForSingleObject(self.show_event,0)==0:
            if self.root.state() in ('iconic','withdrawn'):self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        for message in self.audio.messages():self.audio_status.set(message)
        now=time.monotonic()
        if self.running and self.stable.expire(now):
            self.display_reading=Reading('absent',seconds=0)
            self.draw_reading();self.hint.set(self.stable.note)
        interval=.06 if self.fast_confirmation() else .18
        if self.running and now-self.frame_time>=interval:
            self.frame_time=now
            try:
                if not user32.IsWindow(self.hwnd):
                    self.stop(); self.status.set('目标窗口已关闭。')
                elif user32.IsIconic(self.hwnd):
                    self.present(Reading(),observing=False)
                    self.status.set('WGC：窗口已最小化，暂停取帧。')
                else:
                    sample=self.wgc.take()
                    if sample is None:
                        # No new frame is not a new observation. In particular it
                        # must not reset the first-frame conversion candidate.
                        # Clock expiry is already advanced above on every tick.
                        status='WGC：等待新帧（窗口可能静止或停止渲染）。'
                    else:
                        roi,size=sample
                        self.present(self.reader.read_roi(roi, size))
                        status='WGC 正在识别 · 支持后台 · 客户区 '+str(size)
                    if self.status.get()!=status:self.status.set(status)
            except Exception as exc:
                self.present(Reading(),observing=False); self.status.set('读取失败：'+str(exc))
        self.root.after(20 if self.running else 80,self.tick)

    def apply_visibility(self):
        if self.overlay.winfo_ismapped():
            self.config.update(x=self.overlay.winfo_x(),y=self.overlay.winfo_y())
        self.hidden=not self.overlay_visible.get()
        if self.hidden:
            if self.glow:self.glow.hide()
            self.overlay.withdraw();self.background.withdraw()
        else:
            self.ensure_overlay_visible()
        self.save()

    def close(self):
        try:
            self.save()
        except OSError as exc:
            print(f'Could not save settings: {exc}',file=sys.stderr)
        try:
            for task_id in self.root.tk.call('after','info'):
                # Let each widget delete its own registered callback on destruction.
                self.root.tk.call('after','cancel',task_id)
            if self.glow:self.glow.close();self.glow=None
            self.overlay.withdraw();self.background.withdraw()
            self.root.withdraw()
            self.stop()
        finally:
            try:self.audio.close()
            finally:self.root.destroy()


def main():
    # An auto-reset event both guards startup and notifies the existing panel.
    # Windows releases it when the last process exits, including after a crash.
    event=kernel32.CreateEventW(None,False,False,r'Local\BetterSymphoria.ShowPanel')
    error=ctypes.get_last_error()
    if not event:raise ctypes.WinError(error)
    try:
        if error==183:  # ERROR_ALREADY_EXISTS
            if not kernel32.SetEvent(event):raise ctypes.WinError(ctypes.get_last_error())
            return
        root=tk.Tk()
        app=App(root,event)
        root.mainloop()
    finally:
        kernel32.CloseHandle(event)

if __name__=='__main__':
    main()
