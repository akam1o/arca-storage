# Arca Storage textfile collector

Use this optional probe for a single-active pair with the DRBD 8.4 /proc/drbd
format and a host-mounted data filesystem. It requires Python 3.9+, systemd,
rpcinfo and read access to the mount point and /proc/drbd. Run on both nodes
as an unprivileged user. Keep the output directory writable only by the probe
and readable by node_exporter.

~~~sh
python3 arca_textfile.py --minor 0 --vip 192.0.2.10 \
  --mount /exports/example/data --unit arca-storage-api.service \
  --unit nfs-ganesha-host@example.service --directory /run/arca-metrics
~~~

Schedule every 30 seconds and configure node_exporter with
--collector.textfile.directory=/run/arca-metrics. Alert on missing scrapes or
arca_storage_collected_seconds older than two minutes. Failed runs leave the
last complete snapshot in place.

The probe expects one Primary and one Secondary with both disks UpToDate.
Only the Primary should mount the filesystem and run all specified units.
Free space is the filesystem percentage on that node only. Check thin pool
allocation separately if overcommitting. Both peers issue an NFSv4 NULL RPC
to TCP port 2049 on the VIP. This verifies RPC reachability without writing
data. Client export permissions and filesystem I/O need separate checks.

Run tests with python3 -m unittest discover -s contrib/node_exporter.
