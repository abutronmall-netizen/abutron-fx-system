#!/usr/bin/env python3
"""ABUTRON cold-data preservation, 2026-11-18.
Server -> public-key-encrypted tar/zstd -> Google Drive streaming.
No trading modifications; archival phase NEVER deletes local sources.
"""
import argparse, datetime as dt, fcntl, hashlib, json, os, pathlib, subprocess, sys, time

ROOT=pathlib.Path("/var/lib/abutron-cold-archive-20261118")
RCLONE="/usr/local/sbin/abutron-rclone"
CONF="/etc/abutron/v7-offsite-rclone.conf"
REMOTE="abutron-v7-writer:ABUTRON-HOST-BACKUPS-20261116/ABUTRON-SERVER-COLD-ARCHIVES-20261118"
KEY="<REDACTED>"
SOURCES={
    "restore-drill":"/mnt/abutron-restore-drill-20261105T1420Z",
    "fp-staging":"/home/dcagent/abutron-fpmarkets-staging-20261103",
    "v4-metaeditor-qa":"/home/dcagent/abutron-v4-metaeditor-qa-20261108",
    "v4-wine-test":"/home/dcagent/abutron-v4-wine-test-hrBEf3jh",
    "restore-etc":"/mnt/abutron-restore-drill-20261105T1420Z/etc",
    "restore-run":"/mnt/abutron-restore-drill-20261105T1420Z/run",
    "restore-usr":"/mnt/abutron-restore-drill-20261105T1420Z/usr",
    "restore-root":"/mnt/abutron-restore-drill-20261105T1420Z/root",
    "restore-home":"/mnt/abutron-restore-drill-20261105T1420Z/home",
    "restore-opt":"/mnt/abutron-restore-drill-20261105T1420Z/opt",
    "restore-var":"/mnt/abutron-restore-drill-20261105T1420Z/var",
}
def log(*items):
    print(dt.datetime.now(dt.timezone.utc).isoformat(), *items, flush=True)
def rcmd(*args):
    return [RCLONE,*args,"--config",CONF,"--log-level","ERROR"]
def record(path, val):
    p=ROOT/path
    tmp=p.with_suffix(".tmp")
    with open(tmp,"w") as fp:
        json.dump(val,fp,indent=2,sort_keys=True);fp.write("\n");fp.flush();os.fsync(fp.fileno())
    os.chmod(tmp,0o600)
    os.replace(tmp,p)
def tree_size(p):
    out=subprocess.check_output(["du","-sx","-B1",str(p)],text=True).strip()
    return int(out.split()[0])
def remote_sha(path):
    p=subprocess.Popen(rcmd("cat",path),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    h=hashlib.sha256()
    try:
        while True:
            b=p.stdout.read(4*1024*1024)
            if not b:break
            h.update(b)
    finally:
        p.stdout.close()
    err=p.stderr.read()
    rc=p.wait()
    if rc: raise RuntimeError("REMOTE_READBACK_FAILED "+str(rc)+" "+err.decode(errors="replace")[-250:])
    return h.hexdigest()
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--archive",choices=SOURCES,required=True)
    a=ap.parse_args()
    assert os.geteuid()==0, "REQUIRES_ROOT"
    os.umask(0o077)
    ROOT.mkdir(mode=0o700,exist_ok=True)
    os.chmod(ROOT,0o700)
    lock=os.open(str(ROOT/"archive.lock"),os.O_CREAT|os.O_RDWR,0o600)
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    label=a.archive
    src=pathlib.Path(SOURCES[label])
    assert src.is_dir() and not src.is_symlink() and str(src.resolve())==SOURCES[label], "SOURCE_INVALID"
    before=src.stat()
    log("SOURCE",label,str(src),"device",before.st_dev,"inode",before.st_ino)
    size=tree_size(src)
    log("SOURCE_BYTES",size)
    dest=REMOTE+"/abutron-"+label+"-20261118.tar.zst.gpg"
    receipt=ROOT/(label+".receipt.json")
    if receipt.exists():
        prior=json.loads(receipt.read_text())
        if prior.get("verified") and prior.get("destination")==dest:
            log("SKIP_VERIFIED",label)
            return
    stderrfiles=[open(ROOT/(label+"."+component+".stderr"),"wb") for component in ("tar","zstd","gpg","drive")]
    try:
        tar=subprocess.Popen(["tar","--create","--sparse","--one-file-system",
            "--acls","--xattrs","--numeric-owner","--file","-","--directory",
            str(src.parent),"--",src.name],
            stdout=subprocess.PIPE,stderr=stderrfiles[0])
        zstd=subprocess.Popen(["zstd","--quiet","-1","-T1"],
            stdin=tar.stdout,stdout=subprocess.PIPE,stderr=stderrfiles[1])
        tar.stdout.close()
        gpg=subprocess.Popen(["gpg","--batch","--yes","--trust-model","always",
            "--recipient",KEY,"--compress-algo","none","--encrypt","--output","-"],
            stdin=zstd.stdout,stdout=subprocess.PIPE,stderr=stderrfiles[2])
        zstd.stdout.close()
        drive=subprocess.Popen(rcmd("rcat",dest,
            "--drive-chunk-size","8M","--bwlimit","20M",
            "--retries","3","--low-level-retries","4","--timeout","180s"),
            stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=stderrfiles[3])
        h=hashlib.sha256();out=0;last=time.monotonic()
        try:
            while True:
                data=gpg.stdout.read(4*1024*1024)
                if not data: break
                h.update(data);out+=len(data)
                drive.stdin.write(data)
                if time.monotonic()-last>25:
                    log("STREAM_CIPHERTEXT_MB",round(out/1e6,2))
                    last=time.monotonic()
        except BrokenPipeError:
            log("ERROR_DRIVE_PIPE_CLOSED")
            raise
        finally:
            drive.stdin.close()
            gpg.stdout.close()
        rc=[tar.wait(),zstd.wait(),gpg.wait(),drive.wait()]
        if any(rc):
            raise RuntimeError("TRANSFER_FAILED returncodes="+repr(rc))
        log("ENCRYPTED_UPLOAD_COMPLETE","cipher_bytes",out)
        sha=h.hexdigest()
        log("REMOTE_READBACK_STARTED",sha)
        got=remote_sha(dest)
        if got!=sha:raise RuntimeError("REMOTE_SHA256_MISMATCH")
        log("REMOTE_SHA256_VERIFIED",got)
        after=src.stat()
        if (before.st_dev,before.st_ino)!=(after.st_dev,after.st_ino):
            raise RuntimeError("SOURCE_ROOT_ID_CHANGED")
        receiptdata={
            "source":str(src),"label":label,"destination":dest,
            "source_size_du_bytes":size,"encrypted_bytes":out,
            "sha256":sha,"remote_sha256":got,"verified":True,
            "local_source_deleted":False,"private_recovery_key_not_on_server":True,
            "source_root_dev":before.st_dev,"source_root_ino":before.st_ino,
            "verified_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
        record(label+".receipt.json",receiptdata)
        sidecar=ROOT/(label+".sha256")
        sidecar.write_text(sha+"  "+pathlib.Path(dest).name+"\n")
        try:
            subprocess.run(rcmd("copyto",str(sidecar),dest+".sha256","--immutable"),check=True,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            log("SIDECAR_UPLOADED")
        finally:sidecar.unlink(missing_ok=True)
        log("ARCHIVE_VERIFIED_LOCAL_SOURCE_RETAINED",label)
    finally:
        for f in stderrfiles: f.close()
if __name__=="__main__":
    try:main()
    except Exception as ex:
        log("STOPPED_WITH_ERROR",type(ex).__name__,str(ex)[:300]);sys.exit(2)
