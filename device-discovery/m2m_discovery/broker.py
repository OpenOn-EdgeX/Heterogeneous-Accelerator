"""Mosquitto configuration for discovery: no anonymous login, one login per device, and an
ACL that lets a device write only under its own ID. The topic segment therefore proves who
sent a message, which is what the registry relies on."""
from pathlib import Path
import secrets
import subprocess

from m2m_discovery import protocol as P


def acl_text(cse=P.CSE_ID, data_prefix="m2m/images/"):
    return "\n".join([
        "# registry service",
        "user registry",
        "topic read /oneM2M/reg_req/+/%s/json" % cse,
        "topic read /oneM2M/req/+/%s/json" % cse,
        "topic write /oneM2M/reg_resp/+/%s/json" % cse,
        "topic write /oneM2M/resp/+/%s/json" % cse,
        "topic read %s+" % P.PRESENCE_PREFIX,
        "topic write %s" % P.PROBE_TOPIC,
        "",
        "# every other login is a device; %u is its login = device ID",
        "pattern write /oneM2M/reg_req/%%u/%s/json" % cse,
        "pattern write /oneM2M/req/%%u/%s/json" % cse,
        "pattern read /oneM2M/reg_resp/%%u/%s/json" % cse,
        "pattern read /oneM2M/resp/%%u/%s/json" % cse,
        "pattern readwrite %s%%u" % P.PRESENCE_PREFIX,
        "pattern read %s" % P.PROBE_TOPIC,
        "pattern write %s%%u" % data_prefix,
        "",
    ])


def write_config(directory, listeners, logins, cse=P.CSE_ID, run_as=None):
    """listeners: [(address, port)]; logins: names. Returns {login: password}; files are 0600.
    run_as: the account mosquitto drops to — it must be able to read the password and ACL files
    (mosquitto's default is the 'mosquitto' user, so a root-owned 0600 file is unreadable)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    passwords = {name: secrets.token_urlsafe(18) for name in logins}
    password_file = directory / "passwords"
    password_file.touch(mode=0o600)
    for i, (name, password) in enumerate(passwords.items()):
        subprocess.run(["mosquitto_passwd", "-b"] + (["-c"] if i == 0 else []) + [str(password_file), name, password],
                       check=True, capture_output=True)
    password_file.chmod(0o600)
    (directory / "acl").write_text(acl_text(cse))
    lines = (["user " + run_as] if run_as else []) + \
            ["per_listener_settings false", "allow_anonymous false",
             "password_file " + str(password_file), "acl_file " + str(directory / "acl"),
             "persistence false", "log_type error", "log_type warning", "log_type notice",
             "connection_messages true"]
    for address, port in listeners:
        lines.append("listener %d %s" % (port, address))
    (directory / "mosquitto.conf").write_text("\n".join(lines) + "\n")
    for name, password in passwords.items():
        secret = directory / ("%s.password" % name)
        secret.touch(mode=0o600)
        secret.write_text(password)
    return passwords
