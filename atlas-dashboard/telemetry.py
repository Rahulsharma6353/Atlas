"""Measured host samples. No synthetic backfill; no probe thread when UI is closed."""
from collections import deque
from pathlib import Path
import threading
import time
import psutil

class Sampler:
    def __init__(self):
        self.lock = threading.Lock()
        self.samples = deque(maxlen=90)
        self.previous = None
        self.cached = None
        psutil.cpu_percent(interval=None)

    def read(self):
        with self.lock:
            now = time.monotonic()
            if self.cached and now - self.previous[0] < 1:
                return dict(self.cached), list(self.samples)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage(Path(__file__).anchor)
            net = psutil.net_io_counters()
            io = psutil.disk_io_counters()
            cpu = psutil.cpu_percent(interval=None)
            per_cpu = psutil.cpu_percent(interval=None, percpu=True)
            rates = dict(network_rx_bps=None, network_tx_bps=None, disk_read_bps=None, disk_write_bps=None)
            if self.previous:
                elapsed = now-self.previous[0]
                old_net, old_io = self.previous[1:]
                rates['network_rx_bps'] = max(0, net.bytes_recv-old_net.bytes_recv)/elapsed
                rates['network_tx_bps'] = max(0, net.bytes_sent-old_net.bytes_sent)/elapsed
                if io and old_io:
                    rates['disk_read_bps'] = max(0, io.read_bytes-old_io.read_bytes)/elapsed
                    rates['disk_write_bps'] = max(0, io.write_bytes-old_io.write_bytes)/elapsed
            measured = dict(source='psutil', sampled_at=time.time(), cpu_percent=cpu, per_cpu=per_cpu,
                memory_percent=memory.percent, memory_used=memory.used, memory_total=memory.total,
                disk_percent=disk.percent, disk_used=disk.used, disk_total=disk.total,
                disk_path=str(Path(__file__).anchor), boot_time=psutil.boot_time(),
                temperature_c=None, temperature_status='Unavailable: no supported temperature sensor', **rates)
            self.samples.append({k: measured[k] for k in ['sampled_at','cpu_percent','memory_percent','network_rx_bps','network_tx_bps']})
            self.previous = now, net, io
            self.cached = measured
            return dict(measured), list(self.samples)

sampler = Sampler()
