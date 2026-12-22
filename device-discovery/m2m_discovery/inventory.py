"""What this machine is, read from the machine itself (standard library, Python 3.8+).
Every reader takes a root so tests can point it at a fake /proc and /sys."""
import hashlib
import os
from pathlib import Path
import platform
import socket
import subprocess

SKIP_BLOCK = ("loop", "ram", "nbd", "zram", "dm-", "sr", "md")
# PCI class 0x12xxxx = processing accelerator; 0x03xxxx = display (GPUs).
PCI_VENDOR = {"0x10de": "NVIDIA", "0x1ed2": "FuriosaAI", "0x8086": "Intel", "0x1002": "AMD"}


def _read(path):
    try:
        return Path(path).read_text(errors="replace").strip("\x00\n ")
    except OSError:
        return ""


def cpu(root="/"):
    info = _read(Path(root, "proc/cpuinfo"))
    fields = {}
    for line in info.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields.setdefault(key.strip(), value.strip())
    model = fields.get("model name") or fields.get("Hardware") or ""
    if not model and fields.get("CPU part"):
        model = "ARM implementer %s part %s" % (fields.get("CPU implementer", "?"), fields["CPU part"])
    cores = sum(1 for line in info.splitlines() if line.startswith("processor"))
    return dict(model=model or "unknown", cores=cores or os.cpu_count() or 0)


def memory_mb(root="/"):
    for line in _read(Path(root, "proc/meminfo")).splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) // 1024
    return 0


def block_devices(root="/"):
    out = []
    base = Path(root, "sys/block")
    for entry in sorted(base.iterdir()) if base.is_dir() else []:
        if entry.name.startswith(SKIP_BLOCK):
            continue
        sectors = _read(entry / "size")
        size_gb = round(int(sectors) * 512 / 1e9, 1) if sectors.isdigit() else 0
        if not size_gb:
            continue
        out.append(dict(name=entry.name, size_gb=size_gb, model=_read(entry / "device/model") or None))
    return out


def cameras(root="/"):
    base = Path(root, "sys/class/video4linux")
    return [dict(name=entry.name, label=_read(entry / "name") or None)
            for entry in sorted(base.iterdir())] if base.is_dir() else []


def pci_accelerators(root="/"):
    out = []
    base = Path(root, "sys/bus/pci/devices")
    for entry in sorted(base.iterdir()) if base.is_dir() else []:
        klass = _read(entry / "class")
        if not (klass.startswith("0x12") or klass.startswith("0x0302") or klass.startswith("0x0300")):
            continue
        vendor = _read(entry / "vendor")
        if klass.startswith("0x0300") and vendor != "0x10de":
            continue   # onboard VGA (BMC) is not an accelerator
        out.append(dict(kind="npu" if klass.startswith("0x12") else "gpu", pci=entry.name,
                        vendor=PCI_VENDOR.get(vendor, vendor), device_id=_read(entry / "device")))
    return out


def nvidia_gpus(run=subprocess.run):
    try:
        proc = run(["nvidia-smi", "--query-gpu=name,memory.total,uuid", "--format=csv,noheader,nounits"],
                   capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode:
        return []
    gpus = []
    for line in proc.stdout.decode(errors="replace").splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit():
            gpus.append(dict(model=parts[0], memory_mb=int(parts[1]), uuid=parts[2]))
    return gpus


def hardware_label(root="/"):
    """Stable per-machine label. Hashed: the raw machine-id is not something to broadcast."""
    seed = _read(Path(root, "etc/machine-id")) or _read(Path(root, "sys/class/dmi/id/product_uuid"))
    if not seed:
        base = Path(root, "sys/class/net")
        macs = [_read(e / "address") for e in sorted(base.iterdir()) if e.name != "lo"] if base.is_dir() else []
        seed = ",".join(m for m in macs if m and m != "00:00:00:00:00:00")
    if not seed:
        raise RuntimeError("no stable hardware identifier on this machine")
    return "hw-" + hashlib.sha256(seed.encode()).hexdigest()[:20]


def product(root="/"):
    """(manufacturer, model) from DMI on PCs, the device tree on ARM boards."""
    man = _read(Path(root, "sys/class/dmi/id/sys_vendor"))
    mod = _read(Path(root, "sys/class/dmi/id/product_name"))
    tree = _read(Path(root, "proc/device-tree/model"))
    if tree and not mod:
        man, _, mod = tree.partition(" ")
    return man or "unknown", mod or "unknown"


def collect(root="/", run=subprocess.run):
    """→ dict(dvi=oneM2M deviceInfo fields, cap=detected hardware, lbl=searchable labels)."""
    gpus, accelerators = nvidia_gpus(run), pci_accelerators(root)
    npus = [a for a in accelerators if a["kind"] == "npu"]
    blocks, cams = block_devices(root), cameras(root)
    man, mod = product(root)
    # A computational storage drive shows its own flash as a block device named by the vendor driver.
    csd = any(b["name"].startswith("ngd-") for b in blocks) or "newport" in mod.lower()
    if csd:
        dty = "csd"
    elif gpus or npus:
        dty = "accelerator-server"
    elif cams:
        dty = "camera"
    else:
        dty = "edge-node"
    os_name = ""
    for line in _read(Path(root, "etc/os-release")).splitlines():
        if line.startswith("PRETTY_NAME="):
            os_name = line.split("=", 1)[1].strip('"')
    cap = dict(arch=platform.machine(), cpu=cpu(root), memory_mb=memory_mb(root), gpus=gpus, npus=npus,
               storage=blocks, cameras=cams)
    lbl = ["dty:" + dty, "arch:" + cap["arch"]]
    lbl += ["gpu:%d" % len(gpus)] if gpus else []
    lbl += ["npu:%d" % len(npus)] if npus else []
    lbl += ["camera:%d" % len(cams)] if cams else []
    dvi = dict(dlb=hardware_label(root), man=man, mod=mod, dty=dty, dvnm=socket.gethostname(),
               osv=os_name or platform.system(), swv=platform.release())
    return dict(dvi=dvi, cap=cap, lbl=lbl)
