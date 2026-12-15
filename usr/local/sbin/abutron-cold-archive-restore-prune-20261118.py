#!/usr/bin/env python3
"""Remove ONLY the inactive Nov 5 restore drill after ALL 7 encrypted parts
have completed verified Google Drive ciphertext readbacks. No live data touched.
"""
import datetime as dt,glob,json,os,pathlib,shutil,subprocess,sys
STATE=pathlib.Path("/var/lib/abutron-cold-archive-20261118")
SRC=pathlib.Path("/mnt/abutron-restore-drill-20261105T1420Z")
PARTS=("etc","run","usr","root","home","opt","var")
RCLONE="/usr/local/sbin/abutron-rclone"
CFG="/etc/abutron/v7-offsite-rclone.conf"
def log(*parts):print(dt.datetime.now(dt.timezone.utc).isoformat(),*parts,flush=True)
def remote(*args):
    return subprocess.check_output([RCLONE,*args,"--config",CFG,"--log-level","ERROR"],text=True)
def main():
    assert os.geteuid()==0
    assert SRC.is_dir() and not SRC.is_symlink() and SRC.resolve()==SRC
    assert sorted(x.name for x in SRC.iterdir())==sorted(PARTS),"EXTRA_ITEMS_PRESERVE"
    assert not SRC.is_mount(),"MOUNTPOINT_PRESERVE"
    st=SRC.stat()
    receipts=[]
    for name in PARTS:
        p=SRC/name
        rec=STATE/("restore-"+name+".receipt.json")
        assert rec.is_file(),("PART_NOT_VERIFIED",name)
        j=json.loads(rec.read_text())
        assert j["verified"] is True and not j["local_source_deleted"]
        assert j["source"]==str(p) and j["label"]=="restore-"+name
        assert p.is_dir() and not p.is_symlink() and p.resolve()==p
        assert (p.stat().st_dev,p.stat().st_ino)==(j["source_root_dev"],j["source_root_ino"])
        assert int(subprocess.check_output(["du","-sx","-B1",str(p)],text=True).split()[0])==j["source_size_du_bytes"]
        remote_info=json.loads(remote("lsjson",j["destination"]))
        assert len(remote_info)==1 and remote_info[0]["Size"]==j["encrypted_bytes"],("REMOTE_SIZE_INVALID",name)
        sidecar=remote("cat",j["destination"]+".sha256").strip()
        assert sidecar.startswith(j["sha256"]+"  "),("REMOTE_SHA_SIDECAR_INVALID",name)
        receipts.append((rec,j))
        log("VERIFIED_PART_PRESENT_ON_DRIVE",name,"cipher_bytes",j["encrypted_bytes"])
    # No active dependency on the old restore-drill directory.
    result=subprocess.run(["grep","-rlF",str(SRC),"/etc/systemd/system"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
    assert not result.stdout,("ACTIVE_UNIT_REFERENCES",result.stdout)
    for d in glob.glob("/proc/[0-9]*"):
        refs=[d+"/cwd",d+"/root"]
        try:refs += [d+"/fd/"+x for x in os.listdir(d+"/fd")]
        except OSError:pass
        for path in refs:
            try:target=os.readlink(path)
            except OSError:continue
            assert not (target==str(SRC) or target.startswith(str(SRC)+"/")),("OPEN_PROCESS_REFERENCE",d,path)
    modified=subprocess.run(["find",str(SRC),"-xdev","-type","f","-newermt","2026-11-15","-print","-quit"],
                             capture_output=True,text=True,check=True)
    assert not modified.stdout,("FRESH_CONTENT_PRESERVE",modified.stdout)
    assert (SRC.stat().st_dev,SRC.stat().st_ino)==(st.st_dev,st.st_ino)
    log("SAFE_TO_PRUNE_RESTORE_DRILL","all_parts_verified",len(receipts))
    shutil.rmtree(SRC)
    assert not SRC.exists()
    now=dt.datetime.now(dt.timezone.utc).isoformat()
    for rec,j in receipts:
        j["local_source_deleted"]=True
        j["deleted_utc"]=now
        tmp=rec.with_suffix(".tmp")
        tmp.write_text(json.dumps(j,indent=2,sort_keys=True)+"\n")
        os.chmod(tmp,0o600);os.replace(tmp,rec)
    summary={"source":str(SRC),"parts":list(PARTS),"verified":True,"deleted_utc":now,
             "source_total_bytes":sum(j["source_size_du_bytes"] for _,j in receipts),
             "remote_encrypted_bytes":sum(j["encrypted_bytes"] for _,j in receipts)}
    dst=STATE/"restore-drill-pruned.json"
    dst.write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n")
    os.chmod(dst,0o600)
    log("RESTORE_DRILL_PRUNED_AFTER_ALL_REMOTE_CHECKS",summary["source_total_bytes"])
    subprocess.run(["df","-h","/"],check=True)
if __name__=="__main__":
    try:main()
    except Exception as e:
        log("PRUNE_REFUSED",type(e).__name__,str(e)[:350]);sys.exit(3)
