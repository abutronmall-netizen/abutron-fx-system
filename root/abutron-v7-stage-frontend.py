#!/usr/bin/env python3
"""Root-only static V7 frontend staging. NO public Caddy cutover or customer access.

Copies exactly three checksum-pinned static files out of an immutable archive
into the inactive root-owned public-release directory.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

ROOT=Path("/home/dcagent/abutron-recovery")
ARCHIVE=ROOT/"releases/abutron-v7-readonly-candidate-20261022-clientfix.tar.gz"
EXPECTED_ARCHIVE="<num>f285766c9f7262dc3327bfff8d68eeb3848c4a0cb5757358013593814"
EXPECTED_CADDY="01d0409a1d478f6d3798a37e19c840ac0aa<num>f74c485c2da7e5a20807b"
PARENT=Path("/var/www/abutron-v7")
DEST=PARENT/"client"
FILES={
  "client/index.html":"7fda6cb6531cd62e5f22bc46d4b7deac88c8d4b50ba3598ad29ca2e0cbd1c22e",
  "client/assets/index-Bi3X6S-L.css":"178290cbd554676db77e40e2e16a8feafc053553366ff678e088e4f8798c1749",
  "client/assets/index-mc9QIao7.js":"343a4e648de81973fd7c<num>d0e6aed54f17259ca05d56003251176b212b9",
}

def sha(data:bytes)->str:
    return hashlib.sha256(data).hexdigest()

def run(*args:str)->None:
    subprocess.run(args,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8)

def http(url:str)->int:
    try:
        with urlopen(url,timeout=7) as response:
            return response.status
    except HTTPError as e:
        return e.code

def verified_static_files()->dict[str,bytes]:
    if not ARCHIVE.is_file() or ARCHIVE.is_symlink():
        raise RuntimeError("RELEASE_ARCHIVE_MISSING")
    if sha(ARCHIVE.read_bytes())!=EXPECTED_ARCHIVE:
        raise RuntimeError("RELEASE_ARCHIVE_SHA_MISMATCH")
    result={}
    with tarfile.open(ARCHIVE,mode="r:gz") as tar:
        members={m.name:m for m in tar.getmembers()}
        for path,expected in FILES.items():
            m=members[path]
            if not m.isfile() or m.size>350_000 or m.size<=0:
                raise RuntimeError("UNEXPECTED_CLIENT_MEMBER_TYPE")
            contents=tar.extractfile(m).read()
            if sha(contents)!=expected:
                raise RuntimeError("CLIENT_MEMBER_SHA_MISMATCH")
            result[path.removeprefix("client/")]=contents
    if len(result)!=3:
        raise RuntimeError("CLIENT_ASSET_COUNT_INVALID")
    if b"V7" not in result["index.html"] and b"root" not in result["index.html"]:
        raise RuntimeError("CLIENT_INDEX_NOT_RECOGNIZED")
    return result

def main()->None:
    if os.geteuid()!=0:
        raise RuntimeError("ROOT_BITVISE_REQUIRED")
    run("/usr/bin/systemctl","is-active","--quiet","caddy.service")
    run("/usr/bin/systemctl","is-active","--quiet","abutron-v7-api.service")
    if http("https://api.abutronfx.online/")!=503:
        raise RuntimeError("PUBLIC_API_NOT_LOCKED")
    if http("https://abutronfx.online/")!=200:
        raise RuntimeError("PUBLIC_MAINTENANCE_NOT_HEALTHY")
    config=Path("/etc/caddy/Caddyfile")
    if sha(config.read_bytes())!=EXPECTED_CADDY:
        raise RuntimeError("CADDY_CONFIG_CHANGED_ABORT")
    if DEST.exists() or DEST.is_symlink():
        raise RuntimeError("STAGING_DIRECTORY_ALREADY_PRESENT_ABORT")
    if PARENT.exists():
        s=PARENT.stat()
        if PARENT.is_symlink() or s.st_uid!=0 or s.st_mode&0o022:
            raise RuntimeError("PARENT_OWNER_OR_MODE_UNSAFE")
    else:
        PARENT.mkdir(mode=0o755)
    os.chown(PARENT,0,0)
    os.chmod(PARENT,0o755)
    data=verified_static_files()
    temp=Path(tempfile.mkdtemp(prefix=".v7-client-",dir=PARENT))
    placed=False
    try:
        temp.chmod(0o755)
        (temp/"assets").mkdir(mode=0o755)
        for relative,content in data.items():
            target=temp/relative
            with target.open("xb") as out:
                out.write(content)
            target.chmod(0o644)
            os.chown(target,0,0)
        os.chown(temp,0,0)
        os.chown(temp/"assets",0,0)
        for relative,content in data.items():
            if sha((temp/relative).read_bytes())!=sha(content):
                raise RuntimeError("POST_STAGE_ASSET_HASH_MISMATCH")
        if DEST.exists() or DEST.is_symlink():
            raise RuntimeError("STAGE_TARGET_RACE_ABORT")
        temp.rename(DEST)
        placed=True
        if sha(config.read_bytes())!=EXPECTED_CADDY:
            raise RuntimeError("CADDY_WAS_CHANGED_DURING_STAGING")
        if http("https://api.abutronfx.online/")!=503:
            raise RuntimeError("PUBLIC_API_UNEXPECTEDLY_EXPOSED")
        if http("https://abutronfx.online/")!=200:
            raise RuntimeError("PUBLIC_MAINTENANCE_DID_NOT_PERSIST")
        print("V7_STATIC_FRONTEND_ROOT_STAGING_PASS files=3 sha256_verified=true")
        print("PUBLIC_CADDY_UNCHANGED; EXTERNAL_CUSTOMERS_NOT_ENABLED")
        print("STAGED_ASSETS_READY_BUT_RELEASE_APPROVAL_STILL_REQUIRED")
    except Exception:
        if placed and DEST.exists():
            shutil.rmtree(DEST)
        raise
    finally:
        if temp.exists():
            shutil.rmtree(temp)

if __name__=="__main__":
    main()
