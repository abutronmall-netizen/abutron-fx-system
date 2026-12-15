#!/usr/bin/env python3
"""ABUTRON 2026-11-16 append-only encrypted historical backup export.
No source deletions. Uses private Abutron OG Google Drive pinned rclone remote.
Archives are public-key encrypted; the private key is not on the server.
"""
import datetime
import fcntl
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time

SOURCE = pathlib.Path("/var/backups")
STAGE = pathlib.Path("/var/tmp/abutron-drive-backup-staging-20261116")
STATE = pathlib.Path("/var/lib/abutron-drive-backup-transfer-20261116")
RCLONE = "/usr/local/sbin/abutron-rclone"
CONFIG = "/etc/abutron/v7-offsite-rclone.conf"
REMOTE = "abutron-v7-writer:ABUTRON-HOST-BACKUPS-20261116"
PUBLIC_RECOVERY_KEY = "<REDACTED>"
TARGET = 4_950_000_000

def msg(*args):
    print(datetime.datetime.now(datetime.timezone.utc).isoformat(), *args, flush=True)

def command(args):
    r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode:
        raise RuntimeError("COMMAND_FAILED " + str(args[:3]) + " rc=" + str(r.returncode) + " stderr=" + r.stderr[-380:])
    return r.stdout

def rclone(*parts):
    return [RCLONE, *parts, "--config", CONFIG, "--log-level", "ERROR"]

def plan():
    entries = sorted(SOURCE.iterdir(), key=lambda p: p.name)
    paths = [str(p) for p in entries if not p.name.startswith(".abutron-drive-backup")]
    out = command(["du", "-s", "-B1", "--", *paths])
    sizes = {}
    for line in out.splitlines():
        num, path = line.split("\t", 1)
        rel = pathlib.Path(path).relative_to(SOURCE)
        assert len(rel.parts) == 1 and rel.name not in (".","..")
        sizes[rel.name] = int(num)
    assert len(sizes) == len(paths), (len(sizes),len(paths))
    bins = []
    for name, size in sorted(sizes.items(), key=lambda x: (-x[1],x[0])):
        candidate = next((b for b in bins if b["bytes"] + size <= TARGET), None)
        if candidate is None:
            candidate = {"bytes": 0, "names": []}
            bins.append(candidate)
        candidate["names"].append(name)
        candidate["bytes"] += size
    return bins

def write_json(p, data):
    tmp = p.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(data,f,indent=2,sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,p)
    os.chmod(p,0o600)

def encrypt(names, outfile):
    if outfile.exists():
        outfile.unlink()
    tar = subprocess.Popen(["tar","--create","--file","-","--directory",str(SOURCE),"--",*names],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    zstd = subprocess.Popen(["zstd","--quiet","-1","-T1"],
                            stdin=tar.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    tar.stdout.close()
    gpg = subprocess.Popen(["gpg","--batch","--yes","--trust-model","always",
                            "--recipient", PUBLIC_RECOVERY_KEY, "--compress-algo","none",
                            "--encrypt","--output",str(outfile)],
                           stdin=zstd.stdout, stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    zstd.stdout.close()
    errg = gpg.communicate()[1]
    errz = zstd.communicate()[1]
    errt = tar.communicate()[1]
    if any(v != 0 for v in (tar.returncode,zstd.returncode,gpg.returncode)):
        outfile.unlink(missing_ok=True)
        raise RuntimeError(f"ARCHIVE_PIPELINE_FAILED tar={tar.returncode} zstd={zstd.returncode} gpg={gpg.returncode} "+
                           (errt+errz+errg).decode("utf-8","replace")[-400:])
    os.chmod(outfile,0o600)

def file_digest(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        while True:
            b=f.read(4*1024*1024)
            if not b:break
            h.update(b)
    return h.hexdigest()

def remote_digest(remote_file):
    p = subprocess.Popen(rclone("cat", remote_file), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    h=hashlib.sha256()
    while True:
        data=p.stdout.read(2*1024*1024)
        if not data:break
        h.update(data)
    err=p.communicate()[1]
    if p.returncode:
        raise RuntimeError("DRIVE_READBACK_FAILED:"+err.decode("utf-8","replace")[-260:])
    return h.hexdigest()

def main():
    os.umask(0o077)
    assert os.geteuid() == 0
    for d in (STAGE,STATE):
        d.mkdir(exist_ok=True,mode=0o700)
        os.chmod(d,0o700)
    lock = os.open("/run/lock/abutron-drive-backup-20261116.lock",os.O_CREAT|os.O_RDWR,0o600)
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    saved_plan = STATE / "plan.json"
    if saved_plan.exists() and len(sys.argv)>1 and sys.argv[1]=="--run":
        frozen=json.loads(saved_plan.read_text())
        assert frozen["root"]==str(SOURCE) and frozen["remote"]==REMOTE
        bins=frozen["groups"]
        msg("RESUMING_IMMUTABLE_ORIGINAL_PLAN", len(bins))
    else:
        bins=plan()
        write_json(saved_plan, {"root":str(SOURCE),"remote":REMOTE,
            "deletion_policy":"NO_SOURCE_DELETION_AUTOMATICALLY",
            "key_fingerprint":PUBLIC_RECOVERY_KEY,
            "groups":bins,"created_utc":datetime.datetime.now(datetime.timezone.utc).isoformat()})
    msg("INVENTORY",len(bins),"archive_groups",sum(len(x["names"]) for x in bins),"backup_root_entries",
        round(sum(x["bytes"] for x in bins)/1e9,3),"GB")
    if len(sys.argv)>1 and sys.argv[1]=="--plan":
        for i,b in enumerate(bins,1):msg("PLAN_GROUP",i,"entries",len(b["names"]),"GB",round(b["bytes"]/1e9,3))
        return
    assert len(sys.argv)>1 and sys.argv[1]=="--run", "Use --plan or --run"
    command(rclone("mkdir",REMOTE))
    for i,b in enumerate(bins,1):
        name=f"abutron-host-backups-20261116-part-{i:02d}.tar.zst.gpg"
        dest=REMOTE+"/"+name
        rec=STATE/(f"part-{i:02d}.receipt.json")
        if rec.is_file():
            prior=json.loads(rec.read_text())
            if prior.get("remote_sha256_verified") is True and prior.get("remote_file")==dest:
                msg("SKIP_PREVIOUSLY_VERIFIED_GROUP",i)
                continue
        p=STAGE/name
        msg("ENCRYPT_BEGIN",i,"of",len(bins),"source_GB",round(b["bytes"]/1e9,3))
        encrypt(b["names"],p)
        digest=file_digest(p)
        msg("ENCRYPTED",i,"cipher_MB",round(p.stat().st_size/1e6,2),"sha256",digest)
        command(rclone("copyto",str(p),dest,"--immutable","--drive-chunk-size","8M",
                       "--bwlimit","20M","--retries","3","--low-level-retries","4","--timeout","180s"))
        got=remote_digest(dest)
        if got != digest:
            raise RuntimeError(f"DRIVE_CHECKSUM_MISMATCH_GROUP_{i}")
        sidecar=STAGE/(name+".sha256")
        sidecar.write_text(f"{digest}  {name}\n")
        command(rclone("copyto",str(sidecar),dest+".sha256","--immutable"))
        write_json(rec,{"part":i,"remote_file":dest,"archive_source_entries":b["names"],
            "source_du_bytes":b["bytes"],"cipher_bytes":p.stat().st_size,"cipher_sha256":digest,
            "remote_sha256_verified":True,"completed_utc":datetime.datetime.now(datetime.timezone.utc).isoformat()})
        sidecar.unlink()
        p.unlink()
        msg("DRIVE_READBACK_PASS",i,"of",len(bins), "sha256", digest)
    write_json(STATE/"all-parts-complete.json",
        {"groups":len(bins),"verified":len(bins),
         "local_originals_retained":True,
         "recovery_private_key_not_uploaded":True,
         "complete_utc":datetime.datetime.now(datetime.timezone.utc).isoformat()})
    msg("ALL_GROUPS_CIPHERTEXT_READBACK_VERIFIED",len(bins),"SOURCE_ORIGINALS_NOT_DELETED")

if __name__ == "__main__":
    try:main()
    except Exception as ex:
        msg("STOPPED_WITH_ERROR",type(ex).__name__,str(ex)[:500])
        sys.exit(2)
