"""Single-number, two-phase progress bar; visual animation never changes game state."""
import math
import time
import tkinter as tk
from tkinter import font as tkfont
from azur_promilia_lumi import (DURATION, CAPTURE_FADE, FAN, UNITS, HEIGHT,
                                IDLE, STACK, BREATH, OFF, capture_fade)

TRANSPARENT = '#010203'
STACK_COLOR = '#32b884'
BREATH_COLOR = '#68ffc2'
IDLE_COLOR = '#a5afbd'


def rounded_points(x0,y0,x1,y1,r=8):
    r=max(0,min(r,(x1-x0)/2,(y1-y0)/2))
    return [x0+r,y0,x1-r,y0,x1,y0,x1,y0+r,x1,y1-r,x1,y1,
            x1-r,y1,x0+r,y1,x0,y1,x0,y1-r,x0,y0+r,x0,y0]


class PhaseBar(tk.Canvas):
    def __init__(self,parent,width=360,height=56):
        super().__init__(parent,width=width,height=height,bg=TRANSPARENT,
                         highlightthickness=0,borderwidth=0,cursor='fleur')
        self.width,self.height=width,height
        self.phase='unknown';self.number=None;self.deadline=None;self.paused_remaining=None
        self.running=False
        self.paint_key=None;self.after_id=None
        self.flash_until=0.;self.effect_callback=None
        self.lumi=False
        self.lumi_callback=None
        self.lumi_state=self.previous_lumi=None
        self.transition_start=0.
        self.fraction=0.;self.target=0.;self.last_time=time.monotonic()
        self.track_left,self.track_right=64,width-18
        self.track_top,self.track_bottom=height/2-6,height/2+6
        self.track=self.create_polygon(rounded_points(self.track_left,self.track_top,self.track_right,self.track_bottom,6),
                                       smooth=True,splinesteps=20,fill='#344155',outline='')
        self.fill=self.create_polygon(rounded_points(self.track_left,self.track_top,self.track_left+1,self.track_bottom,6),smooth=True,
                                      splinesteps=16,fill=STACK_COLOR,outline='',state='hidden')
        self.number_font=tkfont.Font(family='Segoe UI',size=20,weight='bold')
        self.visual_scale=1.0
        self.apply_layout(1.0,20)

    def apply_layout(self,overall_scale,number_size,lumi=False):
        self.visual_scale=s=max(.5,min(2.5,float(overall_scale)))
        if self.lumi!=lumi:
            self.lumi=lumi
            self.paint_key=self.lumi_state=self.previous_lumi=None
            self.itemconfigure(self.track,state='hidden' if lumi else 'normal')
            self.itemconfigure(self.fill,state='hidden')
            self.flash_until=0.
        if lumi:
            self.number_size=number_size
            self.width=round(360*s)
            self.height=round(self.width*HEIGHT/UNITS)
            self.configure(width=self.width,height=self.height)
            self.render(time.monotonic())
            return self.width,self.height
        points=max(1,round(float(number_size)*s))
        self.number_font.configure(size=points)
        self.number_pixels=round(self.winfo_fpixels(f'{points}p'))
        slot=max(64*s,max(self.number_font.measure(t) for t in ['88','15','0'])+24*s)
        self.width=round(360*s+slot-64*s)
        self.height=round(max(56*s,self.number_font.metrics('linespace')+16*s))
        self.configure(width=self.width,height=self.height)
        self.track_left,self.track_right=slot,self.width-18*s
        self.track_top,self.track_bottom=self.height/2-6*s,self.height/2+6*s
        self.coords(self.track,*rounded_points(self.track_left,self.track_top,self.track_right,self.track_bottom,6*s))
        self.render(time.monotonic())
        return self.width,self.height

    def set_state(self,running,phase,number,deadline,paused_remaining):
        if (running,phase,number,deadline,paused_remaining)==(
                self.running,self.phase,self.number,self.deadline,self.paused_remaining):
            return
        now=time.monotonic()
        self.running=running
        changed=phase!=self.phase
        self.phase,self.number,self.deadline=phase,number,deadline
        self.paused_remaining=paused_remaining
        self.target=min(1,max(0,(number or 0)/10)) if phase=='stack' else 0
        if changed:self.fraction=self.target
        elif phase=='stack':self.last_time=now
        self.render(now)

    def set_locked(self,locked):
        self.configure(cursor='arrow' if locked else 'fleur')

    def flash(self):
        if self.lumi:return  # The phase change already started the wing fan.
        self.flash_until=time.monotonic()+.55
        self.render(time.monotonic())

    def render_lumi(self,now,active,label,moving,counting):
        if not self.running:
            mode=OFF
        elif active:
            mode=BREATH
        elif self.phase=='stack' and self.number:
            mode=STACK
        else:
            mode=IDLE
        # A new layer or second updates the number without replaying the fan.
        if self.lumi_state is not None and mode!=self.lumi_state[0]:
            self.previous_lumi=self.lumi_state if self.master.winfo_ismapped() else None
            self.transition_start=now
        self.lumi_state=(mode,self.fraction,label) if mode in (STACK,BREATH) else (mode,0,'0')
        index=None
        if self.previous_lumi is not None:
            age=now-self.transition_start
            duration=CAPTURE_FADE if capture_fade(self.previous_lumi[0],mode) else DURATION
            if age>=duration:
                self.previous_lumi=None
            else:
                index=min(FAN['frames']-1,max(0,int(FAN['frames']*age/DURATION)))
        if self.after_id is None and (moving or counting or index is not None) and self.master.winfo_ismapped():
            self.after_id=self.after(16 if index is not None else 33,self.animate)
        if self.lumi_callback:
            self.lumi_callback(self.lumi_state,self.previous_lumi,index)

    def render(self,now):
        dt=max(0,min(.25,now-self.last_time));self.last_time=now
        if not self.running:
            self.fraction=0;color=IDLE_COLOR;label='0'
        elif self.phase=='stack':
            self.fraction+=(self.target-self.fraction)*(1-math.exp(-dt/0.07))
            if abs(self.target-self.fraction)<.0001:self.fraction=self.target
            color=STACK_COLOR;label=str(self.number or 0)
        elif self.phase=='breath':
            remaining=self.paused_remaining if self.paused_remaining is not None else (max(0,self.deadline-now) if self.deadline is not None else self.number)
            self.fraction=min(1,max(0,(remaining or 0)/15))
            color=STACK_COLOR if remaining is not None and remaining<=0 else BREATH_COLOR
            label=str(max(0,math.ceil(remaining-1e-8))) if remaining is not None else '0'
        else:
            self.fraction=0;color=STACK_COLOR;label='0'
        active=self.running and self.phase=='breath' and color==BREATH_COLOR
        if not active:self.flash_until=0
        flash=max(0,min(1,(self.flash_until-now)/.55)) if active else 0
        # A static stack or paused timer needs no animation loop. Changes to
        # state, layout or window visibility trigger their own render.
        moving=self.running and self.phase=='stack' and self.fraction!=self.target
        counting=active and self.deadline is not None and self.paused_remaining is None
        if self.lumi:
            self.render_lumi(now,active,label,moving,counting)
            return
        if self.after_id is None and (moving or counting or flash) and self.master.winfo_ismapped():
            self.after_id=self.after(33,self.animate)
        if flash:
            base=(104,255,194)
            color='#'+''.join(f'{round(v+(255-v)*flash):02x}' for v in base)
        paint_key=(self.running,active,color,label,round(self.fraction*(self.track_right-self.track_left),2),
                   self.width,self.height,self.track_left,self.track_top,self.visual_scale,self.number_pixels)
        if paint_key==self.paint_key:return
        previous=self.paint_key
        self.paint_key=paint_key
        if previous is None or previous[2]!=color:
            self.itemconfigure(self.fill,fill=color)
        if previous is None or previous[:2]!=paint_key[:2]:
            self.itemconfigure(self.track,fill='#344155' if not self.running else ('#245c45' if active else '#1d3e32'))
        if self.fraction<=.001:
            self.itemconfigure(self.fill,state='hidden')
        else:
            right=self.track_left+(self.track_right-self.track_left)*self.fraction
            self.coords(self.fill,*rounded_points(self.track_left,self.track_top,right,self.track_bottom,6*self.visual_scale))
            self.itemconfigure(self.fill,state='normal')
        if self.effect_callback:
            self.effect_callback(label,color,.55+.45*flash if active else 0)

    def animate(self):
        self.after_id=None
        self.render(time.monotonic())

    def destroy(self):
        if self.after_id is not None:
            self.after_cancel(self.after_id);self.after_id=None
        super().destroy()
