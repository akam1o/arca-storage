import ast
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import typer

from arca_storage.cli.commands import bootstrap


def completed(cmd, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)


def assert_redacted(error, *values: str) -> None:
    rendered = str(error)
    for value in values:
        assert value not in rendered


def _verify_settings(client_cidrs):
    return SimpleNamespace(
        storage=SimpleNamespace(vg_name="vg_pool_01", thinpool_name="pool"),
        network=SimpleNamespace(parent_interface="bond0"),
        cluster=SimpleNamespace(drbd_resource="r0", pacemaker_ra_vendor="local"),
        ganesha=SimpleNamespace(config_dir="/etc/ganesha", export_dir="/exports"),
        csi=SimpleNamespace(client_cidrs=client_cidrs),
        timeouts=SimpleNamespace(subprocess_default=30, pacemaker_operation=60),
    )


def _patch_verify_files(monkeypatch, temp_dir):
    config_path = temp_dir / "config.toml"
    config_path.write_text("[csi]\nclient_cidrs = []\n", encoding="utf-8")
    monkeypatch.setattr(bootstrap, "DEFAULT_CONFIG_PATH", config_path)
    monkeypatch.setattr(bootstrap.shutil, "which", lambda binary: f"/usr/bin/{binary}")
    real_exists = Path.exists

    def fake_exists(path):
        rendered = str(path)
        if rendered.startswith(
            ("/etc/arca-storage", "/etc/systemd/system", "/usr/lib/ocf/resource.d")
        ):
            return True
        return real_exists(path)

    monkeypatch.setattr(Path, "exists", fake_exists)


def test_pcs_host_auth_does_not_put_password_in_argv():
    result_process = completed([])

    with patch.object(bootstrap.subprocess, "run", return_value=result_process) as run:
        result = bootstrap._pcs_host_auth(["node-a", "node-b"], "secret-password")

    assert result is result_process
    cmd = run.call_args.args[0]
    assert cmd == ["pcs", "host", "auth", "node-a", "node-b", "-u", "hacluster"]
    assert all("secret-password" not in arg for arg in cmd)
    assert run.call_args.kwargs["input"] == "secret-password\n"
    assert run.call_args.kwargs["check"] is False
    assert run.call_args.kwargs["timeout"] == bootstrap._DEFAULT_COMMAND_TIMEOUT_SECONDS


@pytest.mark.parametrize("nodes", [["node-a", "../node-b"], ["node-a", "--force"]])
def test_pcs_host_auth_rejects_unsafe_nodes(nodes):
    with (
        patch.object(bootstrap.subprocess, "run") as run,
        pytest.raises(ValueError, match="nodes"),
    ):
        bootstrap._pcs_host_auth(nodes, "secret-password")

    run.assert_not_called()


def test_parse_cluster_nodes_requires_distinct_safe_hosts():
    assert bootstrap._parse_cluster_nodes("node-a node-b.example.local") == [
        "node-a",
        "node-b.example.local",
    ]

    with pytest.raises(ValueError, match="nodes"):
        bootstrap._parse_cluster_nodes("node-a node_a")

    with pytest.raises(ValueError, match="unique"):
        bootstrap._parse_cluster_nodes("node-a node-a")


def test_validate_lvm_size_accepts_expected_formats():
    assert (
        bootstrap._validate_lvm_size("80%VG", field="size", allow_percent=True)
        == "80%VG"
    )
    assert (
        bootstrap._validate_lvm_size("100%FREE", field="size", allow_percent=True)
        == "100%FREE"
    )
    assert bootstrap._validate_lvm_size("15.8G", field="metadata_size") == "15.8G"
    assert bootstrap._validate_lvm_size("256K", field="chunk_size") == "256K"


@pytest.mark.parametrize(
    ("value", "allow_percent"),
    [
        ("", False),
        ("0G", False),
        ("-1G", False),
        ("101%VG", True),
        ("80%ORIGIN", True),
        ("15.8G --bad", False),
        ("../size", False),
    ],
)
def test_validate_lvm_size_rejects_unsafe_values(value, allow_percent):
    with pytest.raises(ValueError):
        bootstrap._validate_lvm_size(value, field="size", allow_percent=allow_percent)


@pytest.mark.parametrize(
    ("cluster_name", "nodes"),
    [
        ("../cluster", "node-a node-b"),
        ("arca", "node-a ../node-b"),
    ],
)
def test_pacemaker_cluster_rejects_unsafe_inputs_before_commands(cluster_name, nodes):
    with patch.object(bootstrap, "_run") as run, pytest.raises(typer.Exit):
        bootstrap.pacemaker_cluster(cluster_name, nodes, "secret-password")

    run.assert_not_called()


def test_verify_strict_rejects_empty_csi_client_cidrs(monkeypatch, temp_dir, capsys):
    _patch_verify_files(monkeypatch, temp_dir)
    monkeypatch.setattr(bootstrap, "load_settings", lambda: _verify_settings([]))

    with pytest.raises(typer.Exit) as exc:
        bootstrap.verify(strict=True, check_system=False)

    assert exc.value.exit_code == 2
    assert "csi.client_cidrs is empty" in capsys.readouterr().err


def test_verify_accepts_configured_csi_client_cidrs(monkeypatch, temp_dir, capsys):
    _patch_verify_files(monkeypatch, temp_dir)
    monkeypatch.setattr(
        bootstrap,
        "load_settings",
        lambda: _verify_settings(["10.0.0.0/24", "10.1.0.0/24"]),
    )

    bootstrap.verify(strict=True, check_system=False)

    assert "OK: csi.client_cidrs=10.0.0.0/24,10.1.0.0/24" in capsys.readouterr().out


def test_run_uses_default_timeout():
    result_process = completed(["systemctl", "status"])

    with patch.object(bootstrap.subprocess, "run", return_value=result_process) as run:
        result = bootstrap._run(["systemctl", "status"])

    assert result is result_process
    assert run.call_args.kwargs["timeout"] == bootstrap._DEFAULT_COMMAND_TIMEOUT_SECONDS


def test_run_raises_runtime_error_on_timeout():
    with (
        patch.object(
            bootstrap.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(
                ["drbdadm", "create-md", "secret-resource"], timeout=30
            ),
        ),
        pytest.raises(
            RuntimeError, match="drbdadm create-md timed out after 30s"
        ) as exc_info,
    ):
        bootstrap._run(["drbdadm", "create-md", "secret-resource"])

    assert_redacted(exc_info.value, "secret-resource")


def test_run_required_redacts_command_arguments_and_output():
    with (
        patch.object(
            bootstrap,
            "_run",
            return_value=completed(
                ["drbdadm", "create-md", "secret-resource"],
                20,
                stderr="bad disk secret-resource",
            ),
        ),
        pytest.raises(RuntimeError, match="drbdadm create-md failed") as exc_info,
    ):
        bootstrap._run_required(["drbdadm", "create-md", "secret-resource"])

    assert_redacted(exc_info.value, "bad disk", "secret-resource")


def test_bootstrap_does_not_expose_shell_runner():
    source = Path(bootstrap.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    function_names = {
        node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
    }
    assert "_run_shell" not in function_names

    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            values = [
                item.value
                for item in node.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            ]
            assert values[:2] != ["bash", "-lc"]


def test_apply_drbd_config_runs_missing_steps_with_configured_timeout():
    calls = []
    timeout = 120

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if cmd[:2] == ["drbdadm", "dump-md"]:
            return completed(cmd, 1, stderr="no metadata")
        if cmd[:2] == ["drbdadm", "status"]:
            return completed(cmd, 1, stderr="not up")
        return completed(cmd)

    with patch.object(bootstrap, "_run", side_effect=fake_run):
        bootstrap._apply_drbd_config("r0", primary=True, timeout=timeout)

    assert [cmd for cmd, _kwargs in calls] == [
        ["drbdadm", "dump-md", "r0"],
        ["drbdadm", "create-md", "r0"],
        ["drbdadm", "status", "r0"],
        ["drbdadm", "up", "r0"],
        ["drbdadm", "primary", "--force", "r0"],
    ]
    assert all(kwargs["check"] is False for _cmd, kwargs in calls)
    assert all(kwargs["timeout"] == timeout for _cmd, kwargs in calls)


def test_apply_drbd_config_skips_existing_metadata_and_running_resource():
    with patch.object(
        bootstrap,
        "_run",
        side_effect=[
            completed(["drbdadm", "dump-md", "r0"]),
            completed(["drbdadm", "status", "r0"]),
        ],
    ) as run:
        bootstrap._apply_drbd_config("r0", primary=False)

    assert [call.args[0] for call in run.call_args_list] == [
        ["drbdadm", "dump-md", "r0"],
        ["drbdadm", "status", "r0"],
    ]


def test_apply_drbd_config_raises_on_create_md_failure():
    with (
        patch.object(
            bootstrap,
            "_run",
            side_effect=[
                completed(["drbdadm", "dump-md", "r0"], 1),
                completed(["drbdadm", "create-md", "r0"], 20, stderr="bad disk"),
            ],
        ),
        pytest.raises(RuntimeError, match="drbdadm create-md failed") as exc_info,
    ):
        bootstrap._apply_drbd_config("r0")

    assert_redacted(exc_info.value, "bad disk", "r0")


def test_pacemaker_cluster_auth_failure_redacts_pcs_output(capsys):
    cfg = SimpleNamespace(
        timeouts=SimpleNamespace(subprocess_default=30, pacemaker_operation=60)
    )

    with (
        patch.object(bootstrap, "load_settings", return_value=cfg),
        patch.object(bootstrap, "_run", return_value=completed([])),
        patch.object(
            bootstrap,
            "_pcs_host_auth",
            return_value=completed(
                ["pcs", "host", "auth"], 1, stderr="secret-password node-a node-b"
            ),
        ),
        pytest.raises(typer.Exit),
    ):
        bootstrap.pacemaker_cluster("arca", "node-a node-b", "secret-password")

    captured = capsys.readouterr()
    assert "pcs host auth failed" in captured.err
    assert_redacted(captured.err, "secret-password", "node-a", "node-b")


def test_pacemaker_cluster_setup_failure_redacts_pcs_output(capsys):
    cfg = SimpleNamespace(
        timeouts=SimpleNamespace(subprocess_default=30, pacemaker_operation=60)
    )

    def fake_run(cmd, **_kwargs):
        if cmd[:3] == ["pcs", "cluster", "setup"]:
            return completed(cmd, 1, stderr="secret-password node-a node-b")
        return completed(cmd)

    with (
        patch.object(bootstrap, "load_settings", return_value=cfg),
        patch.object(bootstrap, "_run", side_effect=fake_run),
        patch.object(
            bootstrap, "_pcs_host_auth", return_value=completed(["pcs", "host", "auth"])
        ),
        patch.object(bootstrap.Path, "exists", return_value=False),
        pytest.raises(typer.Exit),
    ):
        bootstrap.pacemaker_cluster("arca", "node-a node-b", "secret-password")

    captured = capsys.readouterr()
    assert "pcs cluster setup failed" in captured.err
    assert_redacted(captured.err, "secret-password", "node-a", "node-b")


def test_render_drbd_config_validates_and_renders():
    rendered = bootstrap._render_drbd_config(
        resource="r0",
        device="/dev/drbd0",
        disk="/dev/nvme0n1p1",
        node1="arca-node-1.example.local",
        node1_ip="192.0.2.10",
        node2="arca-node-2.example.local",
        node2_ip="192.0.2.11",
        port=7788,
    )

    assert "resource r0 {" in rendered
    assert "on arca-node-1.example.local {" in rendered
    assert "device /dev/drbd0;" in rendered
    assert "disk /dev/nvme0n1p1;" in rendered
    assert "address 192.0.2.10:7788;" in rendered


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"resource": "r0\nresource evil"}, "resource"),
        ({"device": "/tmp/drbd0"}, "device"),
        ({"disk": "/dev/../etc/passwd"}, "disk"),
        ({"node1": "node1; bad"}, "node1"),
        ({"node1_ip": "not-an-ip"}, "node1_ip"),
        ({"node2_ip": "2001:db8::1"}, "node2_ip"),
        ({"port": 0}, "port"),
        ({"node2": "node-a"}, "node1 and node2"),
        ({"node2_ip": "192.0.2.10"}, "node1_ip and node2_ip"),
    ],
)
def test_render_drbd_config_rejects_invalid_values(overrides, message):
    kwargs = {
        "resource": "r0",
        "device": "/dev/drbd0",
        "disk": "/dev/nvme0n1p1",
        "node1": "node-a",
        "node1_ip": "192.0.2.10",
        "node2": "node-b",
        "node2_ip": "192.0.2.11",
        "port": 7788,
    }
    kwargs.update(overrides)

    with pytest.raises(ValueError, match=message):
        bootstrap._render_drbd_config(**kwargs)


@pytest.mark.parametrize("vendor", ["../etc", "/tmp", "local/bad", "..", ".hidden", ""])
def test_validate_path_component_rejects_unsafe_ra_vendor(vendor):
    with pytest.raises(ValueError, match="ra_vendor"):
        bootstrap._validate_path_component(vendor, field="ra_vendor")


def test_copy_file_atomically_sets_requested_mode(tmp_path):
    src = tmp_path / "api.env.src"
    src.write_text("ARCA_API_TOKEN=secret\n", encoding="utf-8")
    src.chmod(0o644)
    dst = tmp_path / "api.env"

    bootstrap._copy_file_atomically(src, dst, mode=0o600)

    assert dst.read_text(encoding="utf-8") == "ARCA_API_TOKEN=secret\n"
    assert stat.S_IMODE(dst.lstat().st_mode) == 0o600


def test_copy_file_atomically_refuses_symlink_destination(tmp_path):
    src = tmp_path / "api.env.src"
    src.write_text("ARCA_API_TOKEN=secret\n", encoding="utf-8")
    target = tmp_path / "target"
    target.write_text("unchanged\n", encoding="utf-8")
    dst = tmp_path / "api.env"
    dst.symlink_to(target)

    with pytest.raises(RuntimeError, match="symlinked file"):
        bootstrap._copy_file_atomically(src, dst, mode=0o600)

    assert target.read_text(encoding="utf-8") == "unchanged\n"


def test_lvm_thinpool_uses_configured_subprocess_timeout():
    cfg = SimpleNamespace(
        storage=SimpleNamespace(vg_name="vg_pool_01", thinpool_name="pool"),
        timeouts=SimpleNamespace(subprocess_default=120),
    )
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if cmd[0] in {"pvs", "vgs", "lvs"}:
            return completed(cmd, 1)
        return completed(cmd)

    with (
        patch.object(bootstrap, "load_settings", return_value=cfg),
        patch.object(bootstrap, "_run", side_effect=fake_run),
    ):
        bootstrap.lvm_thinpool(
            pv="/dev/drbd0",
            vg=None,
            thinpool=None,
            size="80%VG",
            metadata_size="15.8G",
            chunk_size="256K",
        )

    assert [cmd[0] for cmd, _kwargs in calls] == [
        "pvs",
        "pvcreate",
        "vgs",
        "vgcreate",
        "lvs",
        "lvcreate",
        "systemctl",
    ]
    assert all(kwargs["timeout"] == 120 for _cmd, kwargs in calls)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"pv": "/tmp/drbd0"}, "pv"),
        ({"vg": "../vg"}, "vg"),
        ({"thinpool": "pool/bad"}, "thinpool"),
        ({"size": "--type=thin"}, "size"),
        ({"size": "101%VG"}, "size"),
        ({"metadata_size": "../meta"}, "metadata_size"),
        ({"chunk_size": "256K --bad"}, "chunk_size"),
    ],
)
def test_lvm_thinpool_rejects_unsafe_command_tokens(kwargs, message):
    cfg = SimpleNamespace(
        storage=SimpleNamespace(vg_name="vg_pool_01", thinpool_name="pool"),
        timeouts=SimpleNamespace(subprocess_default=120),
    )
    params = {
        "pv": "/dev/drbd0",
        "vg": None,
        "thinpool": None,
        "size": "80%VG",
        "metadata_size": "15.8G",
        "chunk_size": "256K",
    }
    params.update(kwargs)

    with (
        patch.object(bootstrap, "load_settings", return_value=cfg),
        patch.object(bootstrap, "_run") as run,
        pytest.raises(typer.Exit),
    ):
        bootstrap.lvm_thinpool(**params)

    run.assert_not_called()


def test_validate_fencing_mode_accepts_profiles_and_rejects_unknown():
    for mode in ("none", "watchdog_qdevice"):
        assert bootstrap._validate_fencing_mode(mode) == mode

    with pytest.raises(ValueError, match="fencing_mode"):
        bootstrap._validate_fencing_mode("watchdog")
    with pytest.raises(ValueError, match="fencing_mode"):
        bootstrap._validate_fencing_mode("ipmi")
    with pytest.raises(ValueError, match="fencing_mode"):
        bootstrap._validate_fencing_mode("poweroff")


def test_pacemaker_cluster_watchdog_qdevice_requires_watchdog_device(capsys):
    cfg = SimpleNamespace(
        timeouts=SimpleNamespace(subprocess_default=30, pacemaker_operation=60)
    )

    with (
        patch.object(bootstrap, "load_settings", return_value=cfg),
        patch.object(bootstrap, "_run", return_value=completed([])),
        patch.object(
            bootstrap,
            "_pcs_host_auth",
            return_value=completed(["pcs", "host", "auth"]),
        ),
        patch.object(bootstrap.Path, "exists", return_value=False),
        pytest.raises(typer.Exit),
    ):
        bootstrap.pacemaker_cluster(
            "arca",
            "node-a node-b",
            "secret-password",
            fencing_mode="watchdog_qdevice",
            qdevice_host="qnetd.example.local",
        )

    assert "watchdog device not found" in capsys.readouterr().err


def test_pacemaker_cluster_watchdog_qdevice_configures_timeout_and_quorum():
    cfg = SimpleNamespace(
        timeouts=SimpleNamespace(subprocess_default=30, pacemaker_operation=60)
    )
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return completed(cmd)

    with (
        patch.object(bootstrap, "load_settings", return_value=cfg),
        patch.object(bootstrap, "_run", side_effect=fake_run),
        patch.object(
            bootstrap,
            "_pcs_host_auth",
            return_value=completed(["pcs", "host", "auth"]),
        ),
        patch.object(bootstrap.Path, "exists", return_value=True),
    ):
        bootstrap.pacemaker_cluster(
            "arca",
            "node-a node-b",
            "secret-password",
            fencing_mode="watchdog_qdevice",
            watchdog_device="/dev/watchdog",
            stonith_watchdog_timeout=40,
            qdevice_host="qnetd.example.local",
        )

    assert ["pcs", "property", "set", "stonith-enabled=true"] in calls
    assert [
        "pcs",
        "property",
        "set",
        "stonith-watchdog-timeout=40",
    ] in calls
    assert [
        "pcs",
        "quorum",
        "device",
        "add",
        "model",
        "net",
        "host=qnetd.example.local",
        "algorithm=ffsplit",
    ] in calls


def test_qnetd_command_installs_and_sets_up_provider():
    cfg = SimpleNamespace(timeouts=SimpleNamespace(subprocess_default=30))
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        if cmd[:4] == ["pcs", "qdevice", "status", "net"]:
            return completed(cmd, returncode=1)
        return completed(cmd)

    with (
        patch.object(bootstrap, "load_settings", return_value=cfg),
        patch.object(bootstrap, "_run", side_effect=fake_run),
        patch.object(
            bootstrap.shutil,
            "which",
            side_effect=lambda name: "/usr/bin/dnf" if name == "dnf" else None,
        ),
    ):
        bootstrap.qnetd(port=5403)

    assert ["dnf", "install", "-y", "corosync-qnetd", "pcs"] in calls
    assert [
        "pcs",
        "qdevice",
        "setup",
        "model",
        "net",
        "--enable",
        "--start",
    ] in calls
    assert ["systemctl", "enable", "--now", "corosync-qnetd"] in calls
