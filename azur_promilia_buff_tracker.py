"""Gameplay state independent of per-frame recognition; clock is supplied by caller."""
import math
from azur_promilia_recognizer import Reading


class BuffTracker:
    HIDDEN_GRACE = 3.0
    END_DISAPPEAR_WINDOW = 1.0
    RECHECK_SECONDS = .4
    RECHECK_FRAMES = 3

    def __init__(self):
        self.stacks = None
        self.breath = False
        self.deadline = None
        self.missing_since = None
        self.timer_paused = False
        self.paused_remaining = None
        self.pending = None
        self.pending_count = 0
        self.pending_time = -1e9
        self.timer_candidate = None
        self.ended = False
        self.last_expiry = -1e9
        self.converted = False
        self.note = '等待可靠读数'

    def _confirmed(self, key, confidence, now, force_two=False):
        if key == self.pending and now-self.pending_time <= .65:
            self.pending_count += 1
        else:
            self.pending, self.pending_count = key, 1
        self.pending_time = now
        return self.pending_count >= 2 or (not force_two and confidence >= .9)

    def _end_breath(self):
        self.breath = False
        self.deadline = None
        self.missing_since = None
        self.timer_paused = False
        self.paused_remaining = None
        self.timer_candidate = None
        self.ended = True

    def _pause_timer(self, now):
        if not self.timer_paused:
            self.paused_remaining = None if self.deadline is None else max(0, self.deadline-now)
            self.deadline = None
            self.timer_paused = True

    def _accept_timer(self, deadline):
        self.deadline = deadline
        self.timer_paused = False
        self.paused_remaining = None
        self.timer_candidate = None

    def expire(self, now):
        """Advance only expiry, without inventing a new capture or confirmation."""
        if not self.breath:
            return False
        elapsed = not self.timer_paused and self.deadline is not None and now >= self.deadline
        hidden = self.missing_since is not None and now-self.missing_since >= self.HIDDEN_GRACE
        if elapsed or hidden:
            if elapsed:
                self.last_expiry = now
            self._end_breath()
            self.pending = None
            self.pending_count = 0
            self.converted = False
            self.note = '风息倒计时已结束' if elapsed else f'风息持续不可见 {self.HIDDEN_GRACE:g} 秒 · 已结束'
            return True
        return False

    def _view(self, now):
        if self.deadline is not None and self.deadline <= now:
            self._end_breath()
            self.note = '风息倒计时已结束'
        if self.breath:
            remaining = self.paused_remaining if self.deadline is None else self.deadline - now
            seconds = None if remaining is None else max(0, math.ceil(remaining-1e-8))
            return Reading('breath', seconds=seconds)
        if self.stacks is not None:
            return Reading('stack', stacks=self.stacks)
        return Reading('absent', seconds=0) if self.ended else Reading()

    def _timer(self, seconds, now):
        if seconds is None:
            self.timer_candidate = None
            self.note = '风息已出现 · 暂停等待数字同步' if self.timer_paused else '风息数字暂不可见 · 按时间估算'
            return
        observed_end = now + seconds
        baseline = now+self.paused_remaining if self.timer_paused and self.paused_remaining is not None else self.deadline
        if baseline is None:
            self._accept_timer(observed_end)
            self.note = '风息计时已确认'
            return
        # Integer display quantization permits roughly one second of uncertainty.
        # Never move the end forward just because the same digit is seen repeatedly.
        delta = observed_end-baseline
        if (-1.3 if self.timer_paused else -.3) <= delta <= 1.15:
            resuming = self.timer_paused
            self._accept_timer(observed_end if resuming else min(self.deadline, observed_end))
            self.note = '风息重新出现 · 已同步剩余时间' if resuming else '风息计时正常'
            return
        candidate = self.timer_candidate
        if (candidate is None or now-candidate['last'] > .65
                or abs(observed_end-candidate['end']) > 1.0):
            candidate = {'end': observed_end, 'start': now, 'last': now, 'count': 1}
        else:
            candidate['end'] = min(candidate['end'], observed_end)
            candidate['last'] = now
            candidate['count'] += 1
        self.timer_candidate = candidate
        if candidate['count'] >= self.RECHECK_FRAMES and now-candidate['start'] >= self.RECHECK_SECONDS-1e-8:
            self._accept_timer(candidate['end'])
            self.note = '风息变化已复检确认'
            return
        self.note = '恢复读数跳变复检中 · 暂停等待同步' if self.timer_paused else '倒计时跳变复检中 · 暂按原计时'

    def update(self, reading, now, observing=True):
        self.converted = False
        self.expire(now)
        if not observing:
            self.pending = None
            self.pending_count = 0
            self.timer_candidate = None
            self.note = '暂停截取 · 风息保持暂停' if self.timer_paused else '暂停截取 · 保留层数 / 按时间估算'
            return self._view(now)

        if reading.state == 'breath':
            if not self.breath:
                # The in-game 1s glyph can linger past the estimated deadline.
                # Do not start a second animation from those trailing frames.
                if (self.ended and now-self.last_expiry < self.END_DISAPPEAR_WINDOW
                        and reading.seconds in (None, 1)):
                    self.pending = None
                    self.pending_count = 0
                    return self._view(now)
                if not self._confirmed(('breath',), reading.confidence, now, force_two=True):
                    self.note = '确认风息出现中 · 保留当前状态'
                    return self._view(now)
                self.converted = self.stacks is not None
                self.breath = True
                self.stacks = None  # Conversion is the only automatic way to clear remembered stacks.
                self.deadline = None
                self.ended = False
            self.missing_since = None
            self.pending = None
            seconds = reading.seconds if reading.seconds is not None and 1 <= reading.seconds <= 15 else None
            self._timer(seconds, now)
            return self._view(now)

        if reading.state == 'stack' and reading.stacks is not None and 1 <= reading.stacks <= 9:
            if self.stacks is not None and reading.stacks < self.stacks:
                self.pending = None
                self.pending_count = 0
                self.note = '层数降低与已知规则不符 · 保留已确认层数'
                return self._view(now)
            if self._confirmed(('stack', reading.stacks), reading.confidence, now, force_two=self.breath):
                self._end_breath()
                self.ended = False
                self.stacks = reading.stacks
                self.note = '风语层数已确认'
                return self._view(now)
            self.note = '层数复检中 · 保留当前状态'
            return self._view(now)

        self.pending = None
        self.pending_count = 0
        self.timer_candidate = None
        if self.breath:
            if self.missing_since is None:
                # OCR exposes whole seconds, so the predicted deadline can trail
                # the actual icon expiry. Do not freeze that final fraction.
                if (not self.timer_paused and self.deadline is not None
                        and self.deadline-now <= self.END_DISAPPEAR_WINDOW+1e-8):
                    self._end_breath()
                    self.note = '风息末秒图标消失 · 已正常结束'
                    return self._view(now)
                self.missing_since = now
                self._pause_timer(now)
            self.note = '风息短暂隐藏 · 已暂停计时'
            return self._view(now)
        if self.stacks is not None:
            self.note = '风语暂不可见 · 保留已确认层数'
            return self._view(now)
        if reading.state == 'absent':
            self.note = '未检测到目标 buff'
            return Reading('absent', seconds=0 if self.ended else None)
        self.note = '等待可靠读数'
        return self._view(now)

