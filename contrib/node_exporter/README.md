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

## Deploy with systemd

Create a dedicated, non-login system user and group named `arca-probe`.
The account needs permission to query systemd and read the data mount.
It needs no sudo privileges. Keep the script owned by root. A dynamic
probe user can lose access to the system bus, and systemd can place its
preserved runtime directory under `/run/private`, outside the exporter's
view. The sample [service](arca-probe.service) uses a fixed account.
The exporter itself can still use a separate dynamic user.

1. Install the script at `/opt/arca-monitoring/arca_textfile.py`.
   Adjust the DRBD minor, VIP, data mount and units in the sample service.
2. Install that service and [timer](arca-probe.timer) under
   `/etc/systemd/system/`. Run `systemctl daemon-reload`, then
   `systemctl enable --now arca-probe.timer`. The timer must also run
   while storage services are stopped.
3. Configure the exporter with the textfile directory above. Start the
   probe before the exporter on boot to avoid an initial missing directory.
   Check the actual endpoint after the oneshot exits and again after the
   next interval. Use the configured address if it differs from this example.

~~~sh
journalctl -u arca-probe.service -n 10
curl -fsS http://127.0.0.1:9100/metrics | grep -E '^(arca_storage_|node_textfile_scrape_error)'
~~~

Expect `node_textfile_scrape_error 0` and an advancing collection time.
Check that `arca_storage_services_healthy` is 1 on both peers. This
requires loaded units that are active on the primary and inactive on the
standby. A failed unit, an unknown unit or a system bus error yields 0
even on the standby. Other metrics continue to update.
