"""
Configuration Module

환경변수 및 설정 관리
"""

import os

# =============================================================================
# Device Plugin 설정
# =============================================================================
RESOURCE_NAME = os.environ.get('KETI_RESOURCE_NAME', 'nvidia.com/gpu')

DEVICE_PLUGIN_PATH = "/var/lib/kubelet/device-plugins"
KUBELET_SOCKET = f"{DEVICE_PLUGIN_PATH}/kubelet.sock"
PLUGIN_SOCKET_NAME = "keti-gpu.sock"
PLUGIN_SOCKET_PATH = f"{DEVICE_PLUGIN_PATH}/{PLUGIN_SOCKET_NAME}"
PLUGIN_API_VERSION = "v1beta1"

# =============================================================================
# 가상 단위 설정
# =============================================================================
# GPU 하나를 몇 개의 가상 단위로 등록할지. 실제 SM·메모리 분할은 하지 않는다(KETRIS 담당).
VGPU_UNITS = int(os.environ.get('KETI_VGPU_UNITS', '10'))

# 장치 상태를 다시 확인하는 주기(초)
HEALTH_INTERVAL = int(os.environ.get('KETI_HEALTH_INTERVAL', '10'))

# =============================================================================
# 로깅 설정
# =============================================================================
LOG_LEVEL = os.environ.get('KETI_LOG_LEVEL', 'INFO')


def get_config_summary() -> dict:
    """현재 설정 요약"""
    return {
        "resource_name": RESOURCE_NAME,
        "vgpu_units": VGPU_UNITS,
        "health_interval": HEALTH_INTERVAL,
    }
