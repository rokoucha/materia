import hashlib
import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import shutil
from urllib.request import urlopen
from zipfile import ZipFile

config = Path("/config")
(config / ".storage").mkdir(exist_ok=True)
# HTTP settings moved from YAML to a UI-managed store in Home Assistant 2026.8.
for name, contents in (("automations.yaml", "[]\n"), ("scripts.yaml", "{}\n"), ("scenes.yaml", "[]\n")):
    if not (config / name).exists():
        (config / name).write_text(contents)
if not (config / ".storage/http").exists():
    from homeassistant.components.http.config import (
        HTTP_STORAGE_SCHEMA, STORAGE_VERSION, STORAGE_MINOR_VERSION,
    )
    stable = HTTP_STORAGE_SCHEMA({
        "server_port": 8123,
        "use_x_forwarded_for": True,
        "trusted_proxies": ["10.244.0.0/16"],
        "ip_ban_enabled": True,
        "login_attempts_threshold": 5,
    })
    stable.update(created_at=datetime.now(timezone.utc).isoformat(), error=None, error_message=None)
    (config / ".storage/http").write_text(json.dumps({
        "version": STORAGE_VERSION, "minor_version": STORAGE_MINOR_VERSION, "key": "http",
        "data": {"stable": stable, "pending": None, "yaml_migration_done": True},
    }))

# Keep UI settings intact while enabling the HAProxy Pod network on upgrades.
http = config / ".storage/http"
marker = config / ".storage/materia-proxy-v6"
if not marker.exists():
    store = json.loads(http.read_text())
    changed = False
    for key in ("stable", "pending"):
        settings = store["data"].get(key)
        if not settings or not settings.get("use_x_forwarded_for"):
            continue
        proxies = settings["trusted_proxies"]
        network = "240b:10:3f6d:1403:1000::/108"
        if "10.244.0.0/16" in proxies and network not in proxies:
            proxies.append(network)
            changed = True
    if changed:
        tmp = http.with_suffix(".tmp")
        tmp.write_text(json.dumps(store))
        tmp.replace(http)
    marker.touch()

version = "v1.2.1"
digest = "e5badaaacaa63cfd6fe733924a05e76d75058836190398598fb24de57cd47ccd"
component = config / "custom_components/auth_oidc"
marker = component / ".release-sha256"
if not marker.exists() or marker.read_text().strip() != digest:
    url = f"https://github.com/christiaangoossens/hass-oidc-auth/releases/download/{version}/hass-oidc-auth.zip"
    with urlopen(url, timeout=60) as response:
        archive = response.read()
    if hashlib.sha256(archive).hexdigest() != digest:
        raise ValueError("OIDC component checksum mismatch")
    with ZipFile(BytesIO(archive)) as package:
        if any(Path(name).is_absolute() or ".." in Path(name).parts for name in package.namelist()):
            raise ValueError("Invalid OIDC archive path")
        if component.exists():
            shutil.rmtree(component)
        component.mkdir(parents=True)
        package.extractall(component)
    marker.write_text(digest + "\n")

# IdPを替えた後、新しいログインの sub を元のユーザーの認証情報に移し、仮のユーザーを消す。
# 認証情報のIDは変えないので、アプリなどの接続は残る。失敗しても Home Assistant は起動させる。
relink = config / ".storage/materia-oidc-relink"
if relink.exists():
    try:
        ids = json.loads(relink.read_text())
        auth = config / ".storage/auth"
        store = json.loads(auth.read_text())
        data = store["data"]
        people = json.loads((config / ".storage/person").read_text())["data"]["items"]
        linked = {person.get("user_id") for person in people}
        # 仮のユーザーには人物を作らないので、逆に指定した時はここで止まる。
        if ids["keep"] not in linked or ids["drop"] in linked:
            raise ValueError("keep must have a person, and drop must not")
        [keep], [drop] = ([c for c in data["credentials"] if c["user_id"] == ids[key] and c["auth_provider_type"] == "auth_oidc"]
                          for key in ("keep", "drop"))
        shutil.copy2(auth, config / ".storage/auth.before-relink")
        keep["data"]["sub"] = drop["data"]["sub"]
        data["users"] = [u for u in data["users"] if u["id"] != ids["drop"]]
        for key in ("credentials", "refresh_tokens"):
            data[key] = [x for x in data[key] if x["user_id"] != ids["drop"]]
        tmp = auth.with_suffix(".tmp")
        tmp.touch(0o600)
        tmp.write_text(json.dumps(store))
        tmp.replace(auth)
        print("Relinked the OIDC credential")
    except Exception as error:
        print(f"Skipped relinking: {error!r}")
    relink.unlink()
