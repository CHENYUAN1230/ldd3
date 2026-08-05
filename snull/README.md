# snull — build, test, and monitor

`snull` is the loopback network driver from *Linux Device Drivers* (LDD3),
chapter 17. It registers two fake ethernet interfaces, `sn0` and `sn1`.
Whenever one of them transmits a packet, the driver XORs the third octet
of the source/destination IP addresses and hands the packet to the other
interface's receive path — so `sn0` and `sn1` end up looking like they're
on two different `/24` subnets that loop back into each other.

Files: `snull.c`, `snull.h`, `Makefile`, `snull_monitor.py`.

## 1. Build

```bash
uname -r
sudo apt install -y linux-headers-$(uname -r) build-essential   # once per machine
cd ~/ldd3-pr/snull
make
```

`make` calls into the kernel's own build system
(`$(MAKE) -C $(KERNELDIR) M=$(PWD) modules`) using the headers matching
your **currently running** kernel — the version has to match exactly, or
`insmod` will refuse to load the module (or worse, silently misread
kernel structs). Produces `snull.ko`.

To also get debug output (needed for the monitor in section 3), build with:

```bash
make clean && make DEBUG=y
```

This defines `SNULL_DEBUG`, which turns on the `PDEBUG()` macro in
`snull.h` — including the `snull-evt:` lines the driver emits at each step
of the tx/rx path (`snull_tx`, `snull_hw_tx`, `snull_enqueue_buf`, the two
interrupt handlers, `snull_rx`, `snull_poll`).

## 2. Load and do a basic sanity check

```bash
sudo insmod snull.ko
sudo dmesg | grep -i snull      # any errors from module_init?
ip link show | grep sn          # should list sn0 and sn1, state DOWN
```

If `insmod` fails with `Key was rejected by service` / `Required key not
available`, Secure Boot is on and refuses to load an unsigned
out-of-tree module — turn it off in the VM's firmware settings.

## 3. Assign IPs and test with ping

The loopback trick only works if the flipped address lands on the
*other* interface's own address, so the fourth octet has to mirror
across the two subnets (this is the LDD3 book's example addressing):

```bash
sudo ip addr add 192.168.0.1/24 dev sn0
sudo ip addr add 192.168.1.2/24 dev sn1
sudo ip link set sn0 up
sudo ip link set sn1 up

ping -c 3 192.168.0.2   # sent from sn0, flips to sn1's own address
ping -c 3 192.168.1.1   # sent from sn1, flips to sn0's own address
```

Both should get 0% packet loss. Pinging anything else (e.g.
`192.168.0.32`) should just time out — the flipped address doesn't match
any local interface, which is expected.

Useful while poking at a specific function:

```bash
sudo tcpdump -i sn0 -e -n -v      # -e: link-layer header, -v: IP header detail
sudo tcpdump -i sn1 -e -n -v      # run in a second terminal
```

A single `ping` produces one TX + one RX event on *both* interfaces
(request out / reply in on the pinging side, request in / reply out on
the other) — match them up by ICMP `id`/`seq`, which stay constant for
one `ping` process's whole run.

You'll also see a handful of `ICMP6, router solicitation` packets right
after `ip link set ... up` — that's normal IPv6 Neighbor Discovery
probing for a router (RFC 4861, up to 3 tries, 4s apart), not anything
snull does; it stops on its own once the interface has been up a while.

### Reloading after a code change

```bash
sudo rmmod snull
make                              # (or `make clean && make DEBUG=y`)
sudo insmod snull.ko
sudo ip addr add 192.168.0.1/24 dev sn0   # rmmod wipes the IPs too
sudo ip addr add 192.168.1.2/24 dev sn1
sudo ip link set sn0 up
sudo ip link set sn1 up
```

## 4. Live packet-flow monitor (`snull_monitor.py`)

`tcpdump` only shows what crosses the wire at the IP layer. The driver
also does a bunch of internal work per packet — pool buffer
get/release, enqueueing onto the twin device's rx_queue, firing the
simulated interrupt, NAPI poll — none of which tcpdump sees.
`snull_monitor.py` tails the kernel log for the `snull-evt:` lines (see
section 1) and renders them as a live, two-column `sn0` / `sn1`
timeline so you can watch e.g. `TX → HW_TX → ENQUEUE → IRQ →
IRQ_ENTER → POLL → RX` happen in order, in real time.

Requires the module to be built with `DEBUG=y` (section 1) — without it
there are no `snull-evt:` lines to tail, and the monitor will just sit
at "waiting for events" forever. It also needs `sn0`/`sn1` to actually
be up and passing traffic — no interface, no events, regardless of the
monitor.

If you're continuing straight from section 3 with a `DEBUG=y` build
already loaded and `sn0`/`sn1` already up, skip straight to running the
monitor. Otherwise (module not loaded yet, or loaded without
`DEBUG=y`), reload it first:

```bash
sudo rmmod snull # only if a non-debug build is already loaded
make clean && make DEBUG=y
sudo insmod snull.ko
sudo ip addr add 192.168.0.1/24 dev sn0
sudo ip addr add 192.168.1.2/24 dev sn1
sudo ip link set sn0 up
sudo ip link set sn1 up
```

Then just run the monitor in its own terminal — it attaches to the
running kernel log, there's nothing module-specific to start:

```bash
python3 snull_monitor.py
```

Then, in a third terminal:

```bash
ping -c 3 192.168.0.2
```

The monitor should print something like:

```
22:52:22.657  sn0 → TX         len=98
22:52:22.657  sn0 → HW_TX      dest=sn1 len=98
22:52:22.658                      sn1 ← ENQUEUE
22:52:22.658                      sn1 ← IRQ        type=RX
22:52:22.658                      sn1 ← IRQ_ENTER  status=0x1 mode=napi
22:52:22.658  sn0 ← IRQ        type=TX
...
22:52:22.658  sn0 → RX         datalen=98 napi=1
22:52:22.658  sn0 → POLL       npackets=1
```

`sn0`/`sn1` are colored (first two device names seen), left column vs.
indented right column separates which device an event belongs to, and
a dashed rule is printed whenever there's a >1s gap between events (so
separate `ping` bursts are visually grouped). Ctrl-C to stop.

It works by running `sudo journalctl -kf -o cat` under the hood and
regex-matching `snull-evt: <event> dev=<name> [key=val ...]` — if you
add more instrumentation, keep that format and the monitor will pick it
up automatically without any code changes on the Python side.

## 5. Teardown

```bash
sudo rmmod snull
```

Unregisters `sn0`/`sn1`, tears down the packet pool, frees the
`net_device`s. Their IPs disappear along with them.
