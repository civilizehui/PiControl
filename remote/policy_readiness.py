"""Read-only evidence of native BYDMMC reference preload; never initializes a policy."""
import os
from pathlib import Path
import re
import stat
import time

ANSI=re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')


class PreloadEvidence:
    def __init__(self,birth):
        self.birth=birth;self.anchored=False;self.state='unknown';self.current=None;self.failed=set();self.reason='未取得本次运控的参考预加载完成记录'
    def feed(self,lines):
        for raw in lines:
            line=ANSI.sub('',raw)
            # An old completion marker in an appended log must never validate a new PID.
            if 'Sim2Real initMotor()' in line or 'Sim2Real started successfully' in line:
                stamp=re.search(r'\[([0-9]+\.[0-9]+)\]',line)
                if stamp and float(stamp.group(1))>=self.birth-2 and not self.anchored:
                    self.anchored=True;self.state='loading';self.reason='原厂正在预加载动作参考数据，请等待完成'
            if not self.anchored:continue
            if 'Loading future file:' in line:
                self.current=line.split('Loading future file:',1)[1].strip();self.state='loading'
            if 'Failed to load future file:' in line or 'Failed to open future file:' in line:
                path=line.split(':',1)[-1].strip()
                self.failed.add(path if path.startswith('/') else self.current or path)
            if 'Finished loading all future files.' in line:
                self.state='ready';self.reason='本次运控已完成动作参考预加载'
    def snapshot(self):
        return dict(state=self.state,reason=self.reason,current=self.current,failed=sorted(self.failed),source='native_process_stdout')


def controller_process():
    found=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():continue
        try:
            args=(proc/'cmdline').read_bytes().split(b'\0')
            if Path(os.fsdecode(args[0])).name!='sim2real_master_node':continue
            ticks=int((proc/'stat').read_text().rsplit(')',1)[1].split()[19])
            output=proc/'fd/1'
            if not stat.S_ISREG(output.stat().st_mode):continue
            boot=int(next(l.split()[1] for l in Path('/proc/stat').read_text().splitlines() if l.startswith('btime ')))
            found.append((proc.name,ticks,boot+ticks/os.sysconf('SC_CLK_TCK'),output.resolve()))
        except (OSError,ValueError,IndexError,StopIteration):continue
    return found[0] if len(found)==1 else None


class NativePreload:
    def __init__(self):
        self.identity=None;self.parser=None;self.reader=None;self.checked=-100;self.result=dict(state='unknown',reason='未取得参考预加载状态')
    def snapshot(self):
        if time.monotonic()-self.checked<.7:return dict(self.result)
        self.checked=time.monotonic()
        try:
            process=controller_process()
            if not process:
                self.result=dict(state='unknown',reason='原厂运控输出不可读，无法确认参考预加载完成');return dict(self.result)
            pid,ticks,birth,path=process;info=path.stat();identity=(pid,ticks,info.st_dev,info.st_ino)
            from inventory import TailReader
            if identity!=self.identity:
                self.identity=identity;self.parser=PreloadEvidence(birth);self.reader=TailReader(path,16*1024*1024)
            generation=self.reader.generation;lines=self.reader.lines()
            if self.reader.generation!=generation and generation:
                self.parser=PreloadEvidence(birth)
            self.parser.feed(lines)
            self.result=dict(self.parser.snapshot(),pid=int(pid),path=str(path))
        except (OSError,ValueError) as exc:
            self.result=dict(state='unknown',reason='参考预加载状态读取失败：'+str(exc))
        return dict(self.result)


_monitor=NativePreload()
def policy_preload():return _monitor.snapshot()


def action_blocker(action,controller):
    if controller.get('fault'):return '原厂策略初始化或关节输出异常，请先检查并重新初始化运控'
    if not action.get('requires_preload'):return ''
    preload=controller.get('preload') or {}
    if preload.get('state')!='ready':return preload.get('reason') or '未确认动作参考预加载完成，暂不触发策略动作'
    references={f['path'] for f in action.get('files',[]) if f.get('role')=='reference'}
    if references.intersection(preload.get('failed',[])):return '此动作参考数据预加载失败，未触发'
    return ''
