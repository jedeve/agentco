"""Write the settings for the Matrix test: keys, passwords and config files, all in matrix/data/ (not in git).

    python3 matrix/setup.py                                   # this machine only
    python3 matrix/setup.py --url https://pc.tailxxxx.ts.net --element-url https://pc.tailxxxx.ts.net:8443

Docker Compose runs this by itself at every start (the matrix-setup service). Run it by hand only to change the addresses or to
see your password. Running it again keeps the keys and your password."""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
from pathlib import Path

HERE = Path(__file__).parent
SERVER_NAME = "agentco.home"  # the part after the ":" in every user id. Cannot be changed without wiping the server.


def give(folder: Path, uid: int, gid: int) -> None:
    for path in [folder, *folder.rglob("*")]:
        os.chown(path, uid, gid)


def main() -> None:
    p = argparse.ArgumentParser(description="Settings for the Matrix test")
    p.add_argument("--url", help="address your browser and phone use for the server (default: as last time, else http://localhost:8008)")
    p.add_argument("--element-url", help="address you open Element at")
    p.add_argument("--auto", action="store_true", help="for the container start: print the password only when it is new")
    args = p.parse_args()

    data = HERE / "data"
    (data / "synapse").mkdir(parents=True, exist_ok=True)
    keys_file = data / "secrets.json"
    new = not keys_file.exists()
    if not new:
        keys = json.loads(keys_file.read_text())
    else:
        keys = {k: secrets.token_urlsafe(32) for k in ("as_token", "hs_token", "registration", "macaroon", "form")}
        keys["boss_password"] = secrets.token_urlsafe(12)
    keys["server_name"] = SERVER_NAME
    try:  # running this again without addresses keeps the ones you had
        before = json.loads((data / "synapse" / "homeserver.yaml").read_text())["public_baseurl"]
    except (OSError, ValueError, KeyError):
        before = "http://localhost:8008"
    url = (args.url or before).rstrip("/")
    element_url = keys["element_url"] = args.element_url or keys.get("element_url", "http://localhost:8081")

    def write(name: str, content: dict) -> None:  # JSON is valid YAML, so Synapse reads these as they are
        path = data / name
        if path.is_dir():  # Docker makes a folder where a file it has to mount does not exist yet
            path.rmdir()
        path.write_text(json.dumps(content, indent=2) + "\n")
        path.chmod(0o600 if name != "element.json" else 0o644)

    write("secrets.json", keys)
    signing = data / "synapse" / "signing.key"  # the server will not start without one, and does not make it itself in Docker
    if not signing.exists():
        seed = base64.b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        signing.write_text(f"ed25519 a_{secrets.token_hex(2)} {seed}\n")
        signing.chmod(0o600)
    write("synapse/homeserver.yaml", {
        "server_name": SERVER_NAME,
        "public_baseurl": url + "/",
        "pid_file": "/data/homeserver.pid",
        "listeners": [{"port": 8008, "type": "http", "tls": False, "x_forwarded": True, "bind_addresses": ["0.0.0.0"],
                       "resources": [{"names": ["client"], "compress": False}]}],
        "database": {"name": "sqlite3", "args": {"database": "/data/homeserver.db"}},
        "log_config": "/data/log.yaml",
        "media_store_path": "/data/media_store",
        "signing_key_path": "/data/signing.key",
        "registration_shared_secret": keys["registration"],
        "macaroon_secret_key": keys["macaroon"],
        "form_secret": keys["form"],
        "enable_registration": False,
        "include_profile_updates_in_sync": True,  # status texts ("In a meeting") reach the apps
        "report_stats": False,
        "federation_domain_whitelist": [],  # a private server: it talks to no other Matrix servers
        "trusted_key_servers": [],
        "encryption_enabled_by_default_for_room_type": "off",
        "extra_well_known_client_content": {"io.element.e2ee": {"default": False, "force_disable": True}},
        "push": {"include_content": False},  # message text never passes through the phone push services
        "app_service_config_files": ["/data/agentco.yaml"],
    })
    write("synapse/log.yaml", {
        "version": 1,
        "formatters": {"f": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
        "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "f"}},
        "root": {"level": "WARNING", "handlers": ["console"]},
        "disable_existing_loggers": False,
    })
    server = SERVER_NAME.replace(".", r"\.")
    write("synapse/agentco.yaml", {  # the application service: lets the bot create and speak as the characters
        "id": "agentco",
        "url": "http://agentco:8000",
        "as_token": keys["as_token"],
        "hs_token": keys["hs_token"],
        "sender_localpart": "agentco",
        "rate_limited": False,
        "namespaces": {
            "users": [{"exclusive": True, "regex": f"@ac_.*:{server}"},
                      {"exclusive": False, "regex": f"@boss:{server}"}],  # so your chats appear without invites to accept
            "aliases": [{"exclusive": True, "regex": f"#ac_.*:{server}"}],
            "rooms": [],
        },
    })
    write("element.json", {
        "default_server_config": {"m.homeserver": {"base_url": url, "server_name": SERVER_NAME}},
        "brand": "Element",
        "disable_custom_urls": True,
        "disable_guests": True,
        "disable_3pid_login": True,
        "setting_defaults": {"UIFeature.registration": False, "UIFeature.passwordReset": False,
                             "Spaces.allRoomsInHome": True},  # list the channels on Home, not only under the company's icon
    })
    owner = HERE.stat()
    ids = {"MATRIX_UID": owner.st_uid, "MATRIX_GID": owner.st_gid}
    (HERE / ".env").write_text("".join(f"{k}={v}\n" for k, v in ids.items()))
    env = HERE.parent / ".env"  # docker compose in the project folder needs to know who owns the server's files
    if env.exists():
        text = env.read_text()
        add = "".join(f"{k}={v}\n" for k, v in ids.items() if not re.search(rf"^{k}=", text, re.M))
        if add:
            env.write_text(text + ("" if text.endswith("\n") else "\n") + add)

    if os.geteuid() == 0:  # in the container: hand the files to whoever needs them
        give(data, HERE.stat().st_uid, HERE.stat().st_gid)  # you
        give(data / "synapse", int(os.environ.get("MATRIX_UID", 1000)), int(os.environ.get("MATRIX_GID", 1000)))  # the server
    if args.auto and not new:
        return
    print(f"Settings written to {data}\n")
    print(f"  Open Element:  {element_url}")
    print(f"  Server (app):  {url}")
    print(f"  Username:      boss\n  Password:      {keys['boss_password']}")


if __name__ == "__main__":
    main()
