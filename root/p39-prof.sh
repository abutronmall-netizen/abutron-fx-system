mkdir -p /root/p39-prof; cd /root/p39-prof
date -Is > start.txt
(vmstat 5 30 > vmstat.txt) &
(systemd-cgtop -b -n 4 -d 40 --order=cpu -P -c > cgtop.txt 2>&1) &
(top -b -d 20 -n 8 -w 200 -o %CPU | grep -v "^$" > top.txt) &
which pidstat iostat >> start.txt 2>&1
(pidstat -u -d -h 20 8 > pidstat.txt 2>&1) &
wait
date -Is >> start.txt
