"""
NPU Device Management Module

NPU 디바이스 탐지 및 관리 (장치 단위)
- FuriosaAI Warboy: /dev/npu{i}* (npu{i}_mgmt, npu{i}pe{j}, npu{i}ch{k} …)
- FuriosaAI RNGD : /dev/rngd/npu{i}* (npu{i}mgmt, bar*, dmar, p2pmem, ch*, pe* …)
실제 장치를 못 찾으면 NPU_DEVICE_COUNT개의 가상 디바이스를 만든다.
PE 단위 분할은 하지 않는다(KETRIS 담당).
"""

import os
import re
import logging
from typing import List, Dict, Optional
from dataclasses import dataclass, field

from ..config import NPU_DEVICE_COUNT, HEALTHY, UNHEALTHY

logger = logging.getLogger(__name__)

DEV_ROOT = os.environ.get("KETI_DEV_ROOT", "/dev")
RNGD_ROOT = os.environ.get("KETI_RNGD_ROOT", os.path.join(DEV_ROOT, "rngd"))


def _list(root: str) -> List[str]:
    try:
        return sorted(os.listdir(root))
    except OSError:
        return []


def _npu_nodes(root: str, index: int) -> List[str]:
    """root 아래에서 NPU index 에 속한 장치 노드 (npu{index} 뒤에 숫자가 오지 않는 이름)."""
    pat = re.compile(rf"^npu{index}(?!\d)")
    return [os.path.join(root, n) for n in _list(root) if pat.match(n)]


@dataclass
class NPUDevice:
    """NPU 디바이스 정보"""
    id: str
    uuid: str
    memory_mb: int
    health: str
    vendor: str = "Unknown"
    model: str = "Unknown"
    index: int = -1
    dev_paths: List[str] = field(default_factory=list)   # Allocate 때 넘길 장치 노드


class NPUManager:
    """
    NPU Device Manager

    역할:
    - NPU 디바이스 탐지
    - 디바이스 상태 관리
    - Device Plugin에 디바이스 정보 제공
    """

    def __init__(self):
        self.devices: List[NPUDevice] = []
        self.initialized = False

    def init(self) -> bool:
        """
        NPU 디바이스 초기화

        Returns:
            True if successful
        """
        try:
            # 실제 NPU 탐지 시도
            real_devices = self._detect_real_devices()

            if real_devices:
                self.devices = real_devices
                logger.info(f"Detected {len(self.devices)} real NPU device(s)")
            else:
                # Placeholder: 가상 디바이스 생성
                self.devices = self._create_virtual_devices()
                logger.info(f"Created {len(self.devices)} virtual NPU device(s) (placeholder)")

            self.initialized = True
            return True

        except Exception as e:
            logger.error(f"Failed to initialize NPU devices: {e}")
            return False

    def _detect_real_devices(self) -> List[NPUDevice]:
        """실제 NPU 디바이스 탐지 (Warboy + RNGD)"""
        return self._detect_warboy() + self._detect_rngd()

    def _detect_warboy(self) -> List[NPUDevice]:
        """FuriosaAI Warboy 탐지: /dev/npu{i}*"""
        devices = []
        indices = sorted({int(m.group(1)) for n in _list(DEV_ROOT)
                          for m in [re.match(r"^npu(\d+)", n)] if m})
        for i in indices:
            nodes = _npu_nodes(DEV_ROOT, i)
            devices.append(NPUDevice(
                id=f"npu-{i}",
                uuid=f"FURIOSA-NPU-{i:04d}",
                memory_mb=16 * 1024,  # 16GB
                health=HEALTHY,
                vendor="FuriosaAI",
                model="Warboy",
                index=i,
                dev_paths=nodes,
            ))
            logger.info(f"Detected Warboy NPU {i}: {len(nodes)} device node(s)")
        return devices

    def _detect_rngd(self) -> List[NPUDevice]:
        """FuriosaAI RNGD 탐지: /dev/rngd/npu{i}mgmt 가 있으면 1기"""
        devices = []
        indices = sorted({int(m.group(1)) for n in _list(RNGD_ROOT)
                          for m in [re.match(r"^npu(\d+)mgmt$", n)] if m})
        for i in indices:
            nodes = _npu_nodes(RNGD_ROOT, i)
            devices.append(NPUDevice(
                id=f"rngd-{i}",
                uuid=f"FURIOSA-RNGD-{i:04d}",
                memory_mb=48 * 1024,  # 48GB HBM3
                health=HEALTHY,
                vendor="FuriosaAI",
                model="RNGD",
                index=i,
                dev_paths=nodes,
            ))
            logger.info(f"Detected RNGD NPU {i}: {len(nodes)} device node(s)")
        return devices

    def _create_virtual_devices(self) -> List[NPUDevice]:
        """가상 NPU 디바이스 생성 (placeholder)"""
        devices = []

        count = NPU_DEVICE_COUNT
        logger.info(f"Creating {count} virtual NPU device(s)")

        for i in range(count):
            device = NPUDevice(
                id=f"npu-{i}",
                uuid=f"VIRTUAL-NPU-{i:04d}",
                memory_mb=16 * 1024,  # 16GB
                health=HEALTHY,
                vendor="KETI",
                model="Virtual-NPU"
            )
            devices.append(device)

        return devices

    def get_devices(self) -> List[NPUDevice]:
        """디바이스 목록 반환"""
        return self.devices

    def get_device(self, device_id: str) -> Optional[NPUDevice]:
        """특정 디바이스 조회"""
        for dev in self.devices:
            if dev.id == device_id:
                return dev
        return None

    def get_healthy_devices(self) -> List[NPUDevice]:
        """Healthy 상태의 디바이스 목록"""
        return [d for d in self.devices if d.health == HEALTHY]

    def set_device_health(self, device_id: str, health: str):
        """디바이스 상태 변경"""
        device = self.get_device(device_id)
        if device:
            device.health = health
            logger.info(f"Device {device_id} health changed to {health}")

    def get_status(self) -> Dict:
        """NPU Manager 상태 요약"""
        return {
            "initialized": self.initialized,
            "total_devices": len(self.devices),
            "healthy_devices": len(self.get_healthy_devices()),
            "devices": [
                {
                    "id": d.id,
                    "uuid": d.uuid,
                    "memory_mb": d.memory_mb,
                    "health": d.health,
                    "vendor": d.vendor,
                    "model": d.model,
                }
                for d in self.devices
            ]
        }

    def print_status(self):
        """상태 출력"""
        status = self.get_status()
        logger.info("=" * 50)
        logger.info("NPU Device Status")
        logger.info("=" * 50)
        logger.info(f"Total: {status['total_devices']}, Healthy: {status['healthy_devices']}")
        for dev in status['devices']:
            logger.info(f"  [{dev['id']}] {dev['vendor']} {dev['model']} - {dev['memory_mb']}MB - {dev['health']}")
        logger.info("=" * 50)


__all__ = ["NPUManager", "NPUDevice"]
