#!/usr/bin/env python3
"""
KETI GPU Plugin
Entry point for the DaemonSet application

노드의 NVIDIA GPU를 찾아 가상 단위로 kubelet에 등록한다.
SM·메모리 분할은 하지 않는다(KETRIS 담당).
"""

import os
import sys
import signal
import logging
import time

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pkg.config import VGPU_UNITS, get_config_summary

# Device Plugin
try:
    from pkg.device_plugin import KETIDevicePlugin, RESOURCE_NAME, HEALTHY
    DEVICE_PLUGIN_AVAILABLE = True
except ImportError as e:
    DEVICE_PLUGIN_AVAILABLE = False
    logging.warning(f"Device Plugin not available: {e}")

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class Application:
    """Main application class"""

    def __init__(self):
        self.running = True

        if not DEVICE_PLUGIN_AVAILABLE:
            raise RuntimeError("Device Plugin not available - proto files not generated?")

        logger.info(f"Config: {get_config_summary()}")
        logger.info("Initializing Device Plugin...")
        self.device_plugin = KETIDevicePlugin()

        signal.signal(signal.SIGTERM, self._signal_handler)
        signal.signal(signal.SIGINT, self._signal_handler)

    def _signal_handler(self, signum, frame):
        """Handle shutdown signals"""
        logger.info(f"Received signal {signum}, shutting down...")
        self.running = False

    def run(self):
        """Main run loop"""
        logger.info("=" * 50)
        logger.info("KETI GPU Plugin Starting...")
        logger.info("=" * 50)

        logger.info(f"Node: {os.environ.get('NODE_NAME', 'unknown')}")
        logger.info(f"Pod: {os.environ.get('POD_NAME', 'unknown')}")

        if self.device_plugin.start():
            logger.info(f"Device Plugin registered: {RESOURCE_NAME}")
        else:
            logger.error("Device Plugin failed to start")
            return

        logger.info("=" * 50)
        logger.info("KETI GPU Plugin is running!")
        logger.info("=" * 50)
        logger.info(f"Resource name: {RESOURCE_NAME} ({VGPU_UNITS} units per GPU)")
        logger.info(f"Pods can request GPU with: resources.limits.{RESOURCE_NAME}: <units>")

        while self.running:
            try:
                self._periodic_status()
                time.sleep(30)
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                time.sleep(5)

        self._shutdown()

    def _periodic_status(self):
        """Periodic status logging"""
        devices = self.device_plugin.get_devices()
        healthy = sum(1 for d in devices if d['health'] == HEALTHY)
        logger.info(f"Status: {healthy}/{len(devices)} healthy GPU units")

    def _shutdown(self):
        """Graceful shutdown"""
        logger.info("Shutting down...")
        self.device_plugin.stop()
        logger.info("KETI GPU Plugin stopped.")


def main():
    """Entry point"""
    import traceback
    try:
        app = Application()
        app.run()
    except Exception as e:
        logger.error(f"Fatal error: {e}")
        traceback.print_exc()
        print(f"FATAL ERROR: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
