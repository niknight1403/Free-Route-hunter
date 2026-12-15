"""Conservative process-local admission control. Remote host RAM is not inferred."""
import os
import threading
from pathlib import Path
MIB=1024**2
def cpu_count():
    try: count=len(os.sched_getaffinity(0))
    except (AttributeError,OSError): count=os.cpu_count() or 1
    try:
        quota,period=Path('/sys/fs/cgroup/cpu.max').read_text().split()
        if quota!='max': count=min(count,max(1,int(quota)//int(period)))
    except (OSError,ValueError,ZeroDivisionError): pass
    return max(1,count)

def available_ram_mib():
    estimates=[]
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                estimates.append(int(line.split()[1])//1024)
    except (OSError,ValueError,IndexError): pass
    try:
        cap=Path('/sys/fs/cgroup/memory.max').read_text().strip()
        if cap!='max':
            used=int(Path('/sys/fs/cgroup/memory.current').read_text())
            estimates.append(max(0,(int(cap)-used)//MIB))
    except (OSError,ValueError): pass
    return min(estimates) if estimates else None

class LocalGuard:
    def __init__(self,max_parallel=1,budget_mib=0,colocated=False):
        self.slots=threading.BoundedSemaphore(min(max_parallel,cpu_count()) if colocated else max_parallel)
        self.budget_mib=budget_mib
        self.colocated=colocated
        self.lock=threading.Lock()
        self.reserved=0
    def limit(self):
        ram=available_ram_mib() if self.colocated else None
        limits=[x for x in (self.budget_mib or None,max(0,ram-256) if ram is not None else None) if x is not None]
        return min(limits) if limits else None
    def acquire(self,size_bytes):
        # Weight size plus 50% and 512 MiB reserve, not a measured KV-cache requirement.
        estimate=(size_bytes*3//2+MIB-1)//MIB+512 if size_bytes else None
        if not self.slots.acquire(blocking=False): return None
        with self.lock:
            cap=self.limit()
            if cap is not None and (estimate is None or self.reserved+estimate>cap):
                self.slots.release()
                return None
            self.reserved+=estimate or 0
        return estimate or 0
    def release(self,ticket):
        with self.lock: self.reserved-=ticket
        self.slots.release()
    def status(self):
        with self.lock:
            return {'cpuCount':cpu_count(),'routerAvailableRamMiB':available_ram_mib(),
                    'colocated':self.colocated,'configuredBudgetMiB':self.budget_mib,
                    'estimatedReservedMiB':self.reserved,'effectiveBudgetMiB':self.limit()}
