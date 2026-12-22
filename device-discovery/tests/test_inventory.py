from pathlib import Path
import subprocess
import tempfile
import unittest

from m2m_discovery import inventory


def write(root, rel, text):
    path = Path(root, rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def no_nvidia(*args, **kwargs):
    raise FileNotFoundError("nvidia-smi")


class InventoryTests(unittest.TestCase):
    def test_csd_board_is_recognised_from_its_flash_device(self):
        with tempfile.TemporaryDirectory() as root:
            write(root, "proc/cpuinfo", "processor\t: 0\nCPU implementer\t: 0x41\nCPU part\t: 0xd03\n"
                                        "processor\t: 1\nprocessor\t: 2\nprocessor\t: 3\n")
            write(root, "proc/meminfo", "MemTotal:        6111708 kB\n")
            write(root, "proc/device-tree/model", "NGDSystems Newport (rev Prototype)\x00")
            write(root, "etc/machine-id", "328947365f4a4e7aadbd8dd8c697bb57\n")
            write(root, "sys/block/ngd-blk/size", "12502446768\n")
            write(root, "sys/block/loop0/size", "100\n")
            facts = inventory.collect(root, run=no_nvidia)
        self.assertEqual(facts["dvi"]["dty"], "csd")
        self.assertEqual((facts["dvi"]["man"], facts["dvi"]["mod"]), ("NGDSystems", "Newport (rev Prototype)"))
        self.assertEqual(facts["cap"]["cpu"], dict(model="ARM implementer 0x41 part 0xd03", cores=4))
        self.assertEqual(facts["cap"]["memory_mb"], 5968)
        self.assertEqual([b["name"] for b in facts["cap"]["storage"]], ["ngd-blk"])
        self.assertTrue(facts["dvi"]["dlb"].startswith("hw-"))
        self.assertNotIn("328947365f", facts["dvi"]["dlb"])   # raw machine-id is not sent

    def test_accelerator_server_from_pci_and_nvidia_smi(self):
        with tempfile.TemporaryDirectory() as root:
            write(root, "proc/cpuinfo", "processor\t: 0\nmodel name\t: AMD EPYC\n")
            write(root, "etc/machine-id", "abc\n")
            write(root, "sys/class/dmi/id/sys_vendor", "Supermicro\n")
            write(root, "sys/class/dmi/id/product_name", "AS-4125GS\n")
            for slot, klass, vendor in (("0000:2a:00.0", "0x030200", "0x10de"), ("0000:be:00.0", "0x120000", "0x1ed2"),
                                        ("0000:03:00.0", "0x030000", "0x1a03")):
                write(root, "sys/bus/pci/devices/%s/class" % slot, klass)
                write(root, "sys/bus/pci/devices/%s/vendor" % slot, vendor)
                write(root, "sys/bus/pci/devices/%s/device" % slot, "0x0001")
            smi = lambda *a, **k: subprocess.CompletedProcess(a, 0, b"RTX PRO 6000, 97887, GPU-895722c8\n", b"")
            facts = inventory.collect(root, run=smi)
        self.assertEqual(facts["dvi"]["dty"], "accelerator-server")
        self.assertEqual(facts["cap"]["gpus"], [dict(model="RTX PRO 6000", memory_mb=97887, uuid="GPU-895722c8")])
        self.assertEqual([(a["kind"], a["vendor"]) for a in facts["cap"]["npus"]], [("npu", "FuriosaAI")])
        self.assertIn("npu:1", facts["lbl"])

    def test_camera_and_no_identity(self):
        with tempfile.TemporaryDirectory() as root:
            write(root, "sys/class/video4linux/video0/name", "USB Camera\n")
            with self.assertRaises(RuntimeError):
                inventory.collect(root, run=no_nvidia)
            write(root, "sys/class/net/eth0/address", "02:42:ac:11:00:02\n")
            facts = inventory.collect(root, run=no_nvidia)
        self.assertEqual(facts["dvi"]["dty"], "camera")
        self.assertEqual(facts["cap"]["cameras"], [dict(name="video0", label="USB Camera")])


if __name__ == "__main__":
    unittest.main()
