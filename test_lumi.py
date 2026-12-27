"""Local rendering and window tests. No game, audio or capture required."""
import json
import math
import tempfile
import time
import tkinter as tk
from tkinter import font as tkfont
from pathlib import Path
from unittest.mock import patch, Mock

import numpy as np

import azur_promilia_overlay as overlay
from azur_promilia_lumi import (CAPTURE_FADE, DURATION, FAN, IDLE, OFF,
                                render_lumi, glyph, prepare_lumi, state_image, state_key)
from azur_promilia_recognizer import Reading


def test_rendering():
    for active in [False, True]:
        for digit in range(10):
            tile = np.asarray(glyph(digit, active)).astype(int)
            r, g, b, a = tile.transpose(2, 0, 1)
            assert ((a > 240) & (np.minimum(np.minimum(r, g), b) > 248)).sum() > 35
            assert ((a > 100) & (g-r > 50)).sum() > 10
            if active:
                assert np.array_equal(tile, np.asarray(glyph(digit, False)))
    for width in [180, 360, 900]:
        height = round(width*202/560)
        for size in [10, 18, 40]:
            for mode, text in [(OFF, '0'), (IDLE, '0'), (1, '1'), (1, '9'), (2, '15'), (2, '10'), (2, '1')]:
                img, top = render_lumi(width, height, size, (mode, .75, text))
                assert img.size == (width, height+top)
                region = np.asarray(img)[top+int(height*.48):, int(width*.49):]
                assert (region[:,:,:3].min(axis=2)>215).any()
                assert not np.asarray(img)[:top,:,3].any()
    prepare_lumi(360,130)
    off, idle = (OFF, 0, '0'), (IDLE, 0, '0')
    assert state_image(360,130,off).tobytes()!=state_image(360,130,idle).tobytes()
    assert state_image(360,130,off).tobytes()==state_image(360,130,(OFF,1,'0')).tobytes()
    # A capture fade must not trigger the wing fan, even when stopping mid-breath.
    with patch('azur_promilia_lumi.burst', side_effect=AssertionError('unexpected fan')):
        for source, target in [(off,idle), (idle,off), ((2,.6,'9'),off)]:
            end = int(np.ceil(CAPTURE_FADE * FAN['frames'] / DURATION))
            final,_ = render_lumi(360,130,18,target)
            mid,_ = render_lumi(360,130,18,target,source,end//2)
            last,_ = render_lumi(360,130,18,target,source,end)
            assert mid.tobytes()!=final.tobytes() and last.tobytes()==final.tobytes()
    start=time.perf_counter()
    for i in range(30):
        img,top=render_lumi(360,130,18,(2,.99,'15'),(1,.9,'9'),i)
        alpha=np.asarray(img)[:,:,3]
        assert not alpha[0].any()
        if i==17:assert alpha[:top].any()
    print('All glyphs, colours, scale and transition checks passed. 30 frames in',
          round((time.perf_counter()-start)*1000), 'ms')


def test_lumi_pixel_reuse():
    # Intercept the Win32 call only. Compare every cached surface to a fresh render.
    layer = overlay.GlowLayer.__new__(overlay.GlowLayer)
    layer.paint = None
    layer._present = Mock()
    with patch('azur_promilia_glow_layer.render_lumi', wraps=render_lumi) as render:
        for i in range(450):
            seconds = 15 - i/30
            state = (2, seconds/15, str(math.ceil(seconds-1e-8)))
            layer.show_lumi(0, 0, 360, 130, 18, state, None, None)
            expected, top = render_lumi(360, 130, 18, state)
            assert layer.pixels == expected.convert('RGBa').tobytes('raw', 'BGRa')
        draws = render.call_count
        assert draws == 240, draws
        layer.show_lumi(40, 50, 360, 130, 18, state, None, None)
        assert render.call_count == draws
        assert layer._present.call_args.args[:2] == (40, 50-top)
        for i in range(FAN['frames']):
            layer.show_lumi(40, 50, 360, 130, 18, state, (1, .9, '9'), i)
        assert render.call_count == draws + FAN['frames']
        layer.show_lumi(40, 50, 360, 130, 18, state, None, None)
        layer.show_lumi(40, 50, 360, 130, 19, state, None, None)
        assert render.call_count == draws + FAN['frames'] + 2
    print('Countdown matched 450 frames with', draws, 'renders. All transition frames kept.')


def test_overlay():
    # Exercise the actual Tk and Win32 layered window with an off-screen
    # overlay and an isolated settings file. Never enumerate other windows.
    with tempfile.TemporaryDirectory() as tmp, patch.object(overlay,'ROOT',Path(tmp)), \
         patch.object(overlay,'windows',return_value=[]),patch.object(overlay,'AudioAlert',Mock), \
         patch.object(overlay,'visible_position',return_value=(30000,30000)):
        root=tk.Tk()
        root.withdraw()
        errors=[]
        root.report_callback_exception=lambda exc,val,tb: errors.append(val)
        app=overlay.App(root)
        app.audio.messages.return_value=[]
        try:
            root.update()
            app.ensure_overlay_visible()
            root.update()
            assert not errors, errors
            assert root.title()=='Better Symphoria'
            header=app.choice.master.master.winfo_children()[0]
            title, version=header.winfo_children()
            assert title.cget('text')=='西芙莉雅状态监测' and title.pack_info()['side']=='left'
            assert tkfont.Font(root=root,font=title.cget('font')).actual('weight')=='bold'
            assert version.cget('text')==f'v{overlay.VERSION}' and version.pack_info()['side']=='right'
            assert app.skin_check.cget('text')=='量谱简洁显示'
            assert app.skin_check.instate(['!selected'])
            assert app.glow.visible and app.glow.paint[0]=='lumi'
            assert app.bar.lumi_state==(OFF,0,'0')
            app.running=True
            app.draw_reading()
            assert app.bar.lumi_state==(IDLE,0,'0')
            assert app.bar.previous_lumi==(OFF,0,'0')
            app.bar.render(app.bar.transition_start+CAPTURE_FADE+.01)
            assert app.bar.previous_lumi is None
            app.present(Reading('stack',stacks=3,confidence=1))
            assert app.bar.lumi_state==(1,.3,'3')
            assert app.bar.previous_lumi==(0,0,'0')
            t=app.bar.transition_start
            app.present(Reading('stack',stacks=8,confidence=1))
            assert app.bar.transition_start==t
            app.bar.render(t+DURATION+.01)
            assert app.bar.previous_lumi is None
            for _ in range(2):app.present(Reading('breath',seconds=15,confidence=1))
            assert app.bar.lumi_state[2]=='15'
            assert app.audio.play.call_count==1
            app.bar.render(app.stable.deadline-9.01)
            assert app.bar.lumi_state[2]=='10'
            app.bar.render(app.stable.deadline-8.99)
            assert app.bar.lumi_state[2]=='9' and app.bar.previous_lumi is None
            app.present(Reading('absent'))
            paused=app.bar.lumi_state
            app.bar.render(time.monotonic()+.75)
            assert app.bar.lumi_state==paused
            assert app.stable.expire(time.monotonic()+3.1)
            app.display_reading=Reading('absent',seconds=0)
            app.draw_reading()
            assert app.bar.lumi_state==(0,0,'0')
            app.stop()
            assert app.bar.lumi_state==(OFF,0,'0')
            assert app.bar.previous_lumi==(IDLE,0,'0')
            app.bar.render(app.bar.transition_start+CAPTURE_FADE+.01)
            assert app.bar.previous_lumi is None
            assert app.bar.lumi_state == (OFF, 0, '0')
            assert app.glow.paint[4] == state_key(app.bar.width, app.bar.lumi_state)
            app.skin_check.invoke()
            root.update()
            assert app.skin_check.instate(['selected'])
            assert json.loads(app.config_path.read_text(encoding='utf8'))['lumi'] is False
            assert not app.bar.lumi and app.glow.paint[0]!='lumi'
            original=app.opacity.get()
            app.skin_check.invoke()
            root.update()
            assert app.skin_check.instate(['!selected'])
            assert app.bar.lumi and app.glow.paint[0]=='lumi'
            assert app.bar.lumi_state==(OFF,0,'0')
            assert app.opacity.get()==0
            app.lock_check.invoke()
            root.update()
            assert app.glow.visible and app.locked
            app.visibility_check.invoke()
            root.update()
            assert not app.glow.visible
            app.visibility_check.invoke()
            root.update()
            assert app.glow.visible
            assert not errors,errors
            settings=json.loads(app.config_path.read_text(encoding='utf8'))
            assert settings['background_opacity']==original and settings['lumi']
            print('Tk, Win32 layered surface, readings, pause, settings and skin changes passed.')
        finally:
            app.close()


if __name__=='__main__':
    test_rendering()
    test_lumi_pixel_reuse()
    test_overlay()
