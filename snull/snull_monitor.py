#!/usr/bin/env python3
"""
Live terminal visualizer for snull's packet flow.

Tails the kernel log for the "snull-evt:" lines emitted by snull.c
(only present when built with `make DEBUG=y`) and renders them as a
two-column sn0 / sn1 timeline so you can watch tx -> hw_tx -> enqueue
-> irq -> rx/poll happen in real time while you run `ping`.

Usage:
    sudo insmod snull.ko
    python3 snull_monitor.py
    # in another terminal: ping -c3 192.168.0.2
"""
import re
import subprocess
import sys
import time

EVT_RE = re.compile(r"snull-evt:\s+(\S+)\s+dev=(\S+)(.*)")
KV_RE = re.compile(r"(\w+)=(\S+)")

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
MAGENTA = "\033[35m"
YELLOW = "\033[33m"
GREEN = "\033[32m"

DEV_COLOR = {}
DEV_ORDER = []

EVENT_LABEL = {
    "tx": "TX",
    "hw_tx": "HW_TX",
    "enqueue": "ENQUEUE",
    "irq": "IRQ",
    "irq_enter": "IRQ_ENTER",
    "rx": "RX",
    "poll": "POLL",
}


def dev_color(dev):
    if dev not in DEV_COLOR:
        DEV_COLOR[dev] = CYAN if len(DEV_COLOR) == 0 else MAGENTA
        DEV_ORDER.append(dev)
    return DEV_COLOR[dev]


def fmt_kv(rest):
    pairs = KV_RE.findall(rest)
    return " ".join(f"{DIM}{k}{RESET}={v}" for k, v in pairs)


def print_legend():
    print(f"{BOLD}snull packet-flow monitor{RESET}")
    print(f"  {CYAN}sn0{RESET} / {MAGENTA}sn1{RESET}  — device column (first two devices seen get colored)")
    print("  TX/HW_TX  — driver sending a packet out")
    print("  ENQUEUE   — packet pushed onto the twin device's rx_queue")
    print("  IRQ       — simulated interrupt fired (RX or TX)")
    print("  IRQ_ENTER — the interrupt handler itself running")
    print("  RX/POLL   — packet handed back up to the network stack")
    print(f"{DIM}waiting for events... (run `ping` in another terminal){RESET}\n")


def open_journal():
    cmd = ["sudo", "journalctl", "-kf", "-o", "cat", "-n", "0"]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, bufsize=1)


def main():
    print_legend()
    proc = open_journal()
    last_ts = None
    try:
        for line in proc.stdout:
            m = EVT_RE.search(line)
            if not m:
                continue
            event, dev, rest = m.groups()
            now = time.time()
            gap = "" if last_ts is None else now - last_ts
            last_ts = now
            if gap != "" and gap > 1.0:
                print(f"{DIM}{'-'*60}{RESET}")

            ts = time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now*1000)%1000:03d}"
            color = dev_color(dev)
            label = EVENT_LABEL.get(event, event.upper())
            col_idx = DEV_ORDER.index(dev) if dev in DEV_ORDER else 0
            pad_left = "" if col_idx == 0 else "                    "
            arrow = f"{GREEN}→{RESET}" if event in ("tx", "hw_tx", "poll", "rx") else f"{YELLOW}←{RESET}"

            print(f"{DIM}{ts}{RESET} {pad_left}{color}{BOLD}{dev:>4}{RESET} {arrow} "
                  f"{color}{label:<10}{RESET} {fmt_kv(rest)}")
    except KeyboardInterrupt:
        pass
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
