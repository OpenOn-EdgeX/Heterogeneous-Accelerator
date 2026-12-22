"""
Device Plugin Module - KETI GPU 탐지·가상 단위 등록

- 노드의 실제 NVIDIA GPU를 찾는다 (pkg.gpu)
- GPU마다 VGPU_UNITS개의 가상 단위를 만들어 kubelet에 RESOURCE_NAME으로 등록한다
- 주기적으로 GPU를 다시 확인해 사라진 GPU의 단위는 Unhealthy로 알린다
- Allocate 때는 할당된 단위가 속한 GPU의 장치 노드와 UUID를 넘긴다

SM·메모리를 실제로 나누는 일은 하지 않는다. 분할은 KETRIS가 맡는다.
"""

import os
import logging
import grpc
import time
import threading
from concurrent import futures
from typing import Dict, List

from ..config import (
    RESOURCE_NAME, KUBELET_SOCKET, PLUGIN_SOCKET_NAME, PLUGIN_SOCKET_PATH,
    PLUGIN_API_VERSION, VGPU_UNITS, HEALTH_INTERVAL,
)
from .. import gpu as gpu_discovery

logger = logging.getLogger(__name__)

# Device health
HEALTHY = "Healthy"
UNHEALTHY = "Unhealthy"

# 모든 GPU 컨테이너에 함께 넘기는 제어 노드
CONTROL_NODES = ["nvidiactl", "nvidia-uvm", "nvidia-uvm-tools"]

# Import generated protobuf code
try:
    from . import api_pb2
    from . import api_pb2_grpc
except ImportError:
    logger.warning("Proto files not generated yet. Run generate_proto.sh first.")
    api_pb2 = None
    api_pb2_grpc = None


def unit_id(gpu_index: int, unit: int) -> str:
    return f"keti-gpu{gpu_index}-{unit}"


class KETIDevicePlugin:
    """
    KETI GPU Device Plugin

    - kubelet/EdgeCore에 등록
    - 실제 GPU를 찾아 가상 단위 목록 제공
    - Allocate() 호출 시 해당 GPU의 장치 노드와 UUID 전달
    """

    def __init__(self, discover=gpu_discovery.discover):
        self.discover = discover
        self.server = None
        self.running = False
        self._lock = threading.Lock()

        # 가상 단위 목록과 단위 → GPU 대응
        self.devices: List[dict] = []
        self.unit_gpu: Dict[str, gpu_discovery.GPU] = {}
        self.refresh_devices()

        logger.info(f"KETIDevicePlugin initialized with {len(self.devices)} virtual GPU units")

    # =========================================================================
    # 탐지·상태
    # =========================================================================

    def refresh_devices(self):
        """GPU를 다시 찾아 가상 단위 목록과 상태를 갱신한다.

        한 번 알린 단위는 지우지 않고 Unhealthy로 바꾼다(kubelet이 할당 기록을 들고 있으므로).
        """
        try:
            gpus = self.discover()
        except Exception as e:
            logger.error(f"GPU discovery failed: {e}")
            gpus = []

        present = {}
        for g in gpus:
            healthy = os.path.exists(g.dev_path)
            for u in range(VGPU_UNITS):
                present[unit_id(g.index, u)] = (g, HEALTHY if healthy else UNHEALTHY)

        with self._lock:
            known = {d['id'] for d in self.devices}
            for d in self.devices:
                found = present.get(d['id'])
                d['health'] = found[1] if found else UNHEALTHY
                if found:
                    self.unit_gpu[d['id']] = found[0]
            for uid, (g, health) in present.items():
                if uid not in known:
                    self.devices.append({'id': uid, 'health': health})
                    self.unit_gpu[uid] = g

        logger.debug(f"GPUs: {[(g.index, g.uuid) for g in gpus]}")
        return gpus

    def get_devices(self):
        """Get list of devices for ListAndWatch"""
        with self._lock:
            return [dict(d) for d in self.devices]

    # =========================================================================
    # kubelet 등록
    # =========================================================================

    def start(self):
        """Start the Device Plugin gRPC server"""
        if api_pb2 is None or api_pb2_grpc is None:
            logger.error("Proto files not generated. Cannot start Device Plugin.")
            return False

        if os.path.exists(PLUGIN_SOCKET_PATH):
            os.remove(PLUGIN_SOCKET_PATH)

        self.server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
        api_pb2_grpc.add_DevicePluginServicer_to_server(
            DevicePluginServicer(self), self.server
        )
        self.server.add_insecure_port(f"unix://{PLUGIN_SOCKET_PATH}")
        self.server.start()
        self.running = True

        logger.info(f"Device Plugin server started on {PLUGIN_SOCKET_PATH}")
        self._register_with_kubelet()
        return True

    def _register_with_kubelet(self):
        """Register with kubelet/EdgeCore"""
        if not os.path.exists(KUBELET_SOCKET):
            logger.warning(f"Kubelet socket not found: {KUBELET_SOCKET}")
            logger.warning("Will retry registration when kubelet is ready")
            threading.Thread(target=self._retry_registration, daemon=True).start()
            return

        self._do_register()

    def _retry_registration(self):
        """Retry registration with kubelet"""
        while self.running:
            if os.path.exists(KUBELET_SOCKET):
                try:
                    self._do_register()
                    return
                except Exception as e:
                    logger.error(f"Registration failed: {e}")
            time.sleep(5)

    def _do_register(self):
        """Actually register with kubelet"""
        try:
            channel = grpc.insecure_channel(f"unix://{KUBELET_SOCKET}")
            stub = api_pb2_grpc.RegistrationStub(channel)

            request = api_pb2.RegisterRequest(
                version=PLUGIN_API_VERSION,
                endpoint=PLUGIN_SOCKET_NAME,
                resource_name=RESOURCE_NAME,
                options=api_pb2.DevicePluginOptions(
                    pre_start_required=False,
                    get_preferred_allocation_available=False,
                )
            )

            stub.Register(request)
            logger.info(f"Registered with kubelet: {RESOURCE_NAME}")

        except Exception as e:
            logger.error(f"Failed to register with kubelet: {e}")
            raise

    def stop(self):
        """Stop the Device Plugin server"""
        self.running = False

        if self.server:
            self.server.stop(grace=5)
            logger.info("Device Plugin server stopped")

        if os.path.exists(PLUGIN_SOCKET_PATH):
            os.remove(PLUGIN_SOCKET_PATH)

    # =========================================================================
    # 할당
    # =========================================================================

    def allocate(self, device_ids: List[str]) -> dict:
        """
        할당된 가상 단위가 속한 GPU를 컨테이너에 넘긴다.

        - envs: NVIDIA_VISIBLE_DEVICES(UUID), KETI_GPU_DEVICE_IDS, KETI_GPU_UUIDS, KETI_GPU_UNITS
        - devices: /dev/nvidia<N> + 제어 노드
        """
        logger.info(f"Allocate called for devices: {device_ids}")

        with self._lock:
            gpus = {}
            for uid in device_ids:
                g = self.unit_gpu.get(uid)
                if g is None:
                    logger.warning(f"Unknown device id: {uid}")
                    continue
                gpus[g.index] = g
        selected = [gpus[i] for i in sorted(gpus)]
        uuids = [g.uuid for g in selected]

        envs = {
            "NVIDIA_VISIBLE_DEVICES": ",".join(uuids) if uuids else "void",
            "KETI_GPU_DEVICE_IDS": ",".join(device_ids),
            "KETI_GPU_UUIDS": ",".join(uuids),
            "KETI_GPU_UNITS": str(len(device_ids)),
        }

        dev_root = gpu_discovery.DEV_ROOT
        paths = [g.dev_path for g in selected]
        paths += [os.path.join(dev_root, n) for n in CONTROL_NODES
                  if os.path.exists(os.path.join(dev_root, n))]
        devices = [{"container_path": p, "host_path": p, "permissions": "rw"} for p in paths]

        logger.info(f"Allocation: GPUs={[g.index for g in selected]} units={len(device_ids)}")
        return {"envs": envs, "mounts": [], "devices": devices}


# =============================================================================
# gRPC Servicer
# =============================================================================

if api_pb2_grpc is not None:
    class DevicePluginServicer(api_pb2_grpc.DevicePluginServicer):
        """gRPC Servicer for Device Plugin"""

        def __init__(self, plugin: KETIDevicePlugin):
            self.plugin = plugin

        def GetDevicePluginOptions(self, request, context):
            return api_pb2.DevicePluginOptions(
                pre_start_required=False,
                get_preferred_allocation_available=False,
            )

        def ListAndWatch(self, request, context):
            logger.info("ListAndWatch called")

            while self.plugin.running:
                devices = [api_pb2.Device(ID=d['id'], health=d['health'])
                           for d in self.plugin.get_devices()]
                yield api_pb2.ListAndWatchResponse(devices=devices)
                time.sleep(HEALTH_INTERVAL)
                self.plugin.refresh_devices()

        def Allocate(self, request, context):
            logger.info("Allocate called")

            container_responses = []
            for container_req in request.container_requests:
                allocation = self.plugin.allocate(list(container_req.devicesIDs))
                logger.info(f"[gRPC Response] envs: {allocation['envs']}")
                logger.info(f"[gRPC Response] devices: {allocation['devices']}")

                container_responses.append(api_pb2.ContainerAllocateResponse(
                    envs=allocation['envs'],
                    devices=[
                        api_pb2.DeviceSpec(
                            container_path=d['container_path'],
                            host_path=d['host_path'],
                            permissions=d['permissions'],
                        ) for d in allocation['devices']
                    ],
                ))

            return api_pb2.AllocateResponse(container_responses=container_responses)

        def PreStartContainer(self, request, context):
            return api_pb2.PreStartContainerResponse()

        def GetPreferredAllocation(self, request, context):
            container_responses = []
            for container_req in request.container_requests:
                available = list(container_req.available_deviceIDs)
                size = container_req.allocation_size
                preferred = available[:size] if size <= len(available) else available

                container_responses.append(
                    api_pb2.ContainerPreferredAllocationResponse(deviceIDs=preferred)
                )

            return api_pb2.PreferredAllocationResponse(container_responses=container_responses)


__all__ = ["KETIDevicePlugin", "RESOURCE_NAME"]
