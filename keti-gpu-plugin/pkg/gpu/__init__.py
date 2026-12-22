"""
GPU 탐지 — 노드에 붙은 NVIDIA GPU 목록을 읽는다.

1순위: /proc/driver/nvidia/gpus/<bus>/information
       드라이버가 올린 GPU마다 하나씩 있다. 플러그인 컨테이너에 nvidia-smi가
       없어도 읽을 수 있고, 장치 번호(Device Minor → /dev/nvidia<N>)가 바로 나온다.
2순위: nvidia-smi
       메모리 크기를 덧붙이고, /proc 정보를 못 읽을 때 대신 쓴다.

여기서는 GPU를 찾기만 한다. SM·메모리를 나누는 일은 KETRIS가 맡는다.
"""

import glob
import logging
import os
import subprocess
from dataclasses import dataclass
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

PROC_GPUS = os.environ.get("KETI_PROC_GPUS", "/proc/driver/nvidia/gpus")
DEV_ROOT = os.environ.get("KETI_DEV_ROOT", "/dev")


@dataclass
class GPU:
    index: int                      # Device Minor (/dev/nvidia<index>)
    uuid: str
    model: str
    bus_id: str = ""
    memory_mb: Optional[int] = None

    @property
    def dev_path(self) -> str:
        return os.path.join(DEV_ROOT, f"nvidia{self.index}")


def _parse_information(text: str) -> Dict[str, str]:
    fields = {}
    for line in text.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    return fields


def from_proc(root: str = PROC_GPUS) -> List[GPU]:
    """/proc/driver/nvidia/gpus/*/information 에서 GPU 목록을 읽는다."""
    gpus = []
    for path in sorted(glob.glob(os.path.join(root, "*", "information"))):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                info = _parse_information(f.read())
        except OSError as e:
            logger.warning(f"Cannot read {path}: {e}")
            continue
        if info.get("GPU Excluded", "No").lower().startswith("y"):
            continue
        minor, uuid = info.get("Device Minor", ""), info.get("GPU UUID", "")
        if not minor.isdigit() or not uuid:
            continue
        gpus.append(GPU(index=int(minor), uuid=uuid, model=info.get("Model", ""),
                        bus_id=info.get("Bus Location", os.path.basename(os.path.dirname(path)))))
    return sorted(gpus, key=lambda g: g.index)


def from_nvidia_smi(run=subprocess.run) -> List[GPU]:
    """nvidia-smi 로 GPU 목록을 읽는다. 없거나 실패하면 빈 목록.

    nvidia-smi 의 index 는 PCI 순서라 Device Minor 와 다를 수 있다.
    /proc 정보가 없을 때만 index 를 장치 번호로 쓴다.
    """
    try:
        proc = run(["nvidia-smi", "--query-gpu=index,uuid,name,memory.total,pci.bus_id",
                    "--format=csv,noheader,nounits"], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode:
        return []
    gpus = []
    for line in proc.stdout.decode(errors="replace").splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) == 5 and parts[0].isdigit():
            gpus.append(GPU(index=int(parts[0]), uuid=parts[1], model=parts[2], bus_id=parts[4],
                            memory_mb=int(parts[3]) if parts[3].isdigit() else None))
    return gpus


def discover(proc_root: str = PROC_GPUS, run=subprocess.run) -> List[GPU]:
    """노드의 GPU 목록. /proc 정보를 기본으로, 메모리는 nvidia-smi 에서 덧붙인다."""
    gpus = from_proc(proc_root)
    smi = from_nvidia_smi(run)
    if not gpus:
        return smi
    memory = {g.uuid: g.memory_mb for g in smi}
    for g in gpus:
        g.memory_mb = memory.get(g.uuid)
    return gpus


__all__ = ["GPU", "discover", "from_proc", "from_nvidia_smi"]
